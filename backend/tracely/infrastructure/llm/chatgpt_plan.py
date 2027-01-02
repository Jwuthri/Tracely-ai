"""OpenAI's public-client Sign in with ChatGPT flow for local OSS users."""

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import jwt
from sqlalchemy import select

from tracely.config import settings
from tracely.infrastructure.db.chatgpt import ChatGPTConnection
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.llm.provider import decrypt_secret, encrypt_secret

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
TOKEN = ISSUER + "/api/accounts/oauth/token"
PLAN = "chatgpt.tokens.use.direct"
DYNAMIC = "dynamic_agent_client"


class ConnectionError(ValueError):
    """Public errors only. Provider payloads and credentials must stay out of logs."""


def self_hosted():
    return (
        settings.auth_mode in ("local", "dev")
        and not settings.allow_public_signup
        and not settings.billing_enabled
        and not settings.require_project_llm_key
    )


def enabled(user):
    return bool(
        self_hosted()
        and settings.auth_mode == "local"
        and user
        and settings.chatgpt_plan_enabled
        and len(settings.secrets_encryption_key) >= 32
    )


def _read(blob):
    if not blob:
        return {}
    data = decrypt_secret(blob)
    if not data:
        raise ConnectionError("Cannot read the saved ChatGPT connection. Check the encryption key.")
    return json.loads(data)


def _save(data):
    return encrypt_secret(json.dumps(data))


def _get(s, project, user, *, lock=False):
    if not enabled(user):
        raise ConnectionError("ChatGPT plan access is disabled on this installation.")
    return s.get(ChatGPTConnection, (project, user), with_for_update=lock)


def status(project, user):
    if not enabled(user):
        return {"enabled": False, "connected": False}
    with SyncSessionLocal() as s:
        row = _get(s, project, user)
        data = _read(row.credentials) if row else {}
        return {
            "enabled": True,
            "connected": bool(data.get("access_token")),
            "email": data.get("email"),
        }


def begin(project, user, port, localhost):
    with SyncSessionLocal() as s:
        row = _get(s, project, user, lock=True)
        if not row:
            # OpenAI wants one id per host, and the host is this installation, not each person on it.
            host = s.scalar(select(ChatGPTConnection.host_id).limit(1)) or uuid4().urn
            row = ChatGPTConnection(project_id=project, user_id=user, host_id=host)
            s.add(row)
        saved = _read(row.credentials)
        verifier = secrets.token_urlsafe(48)
        pending = dict(
            state=("l." if localhost else "i.") + secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            verifier=verifier,
            until=time.time() + 600,
            redirect_uri=f"http://127.0.0.1:{port}/api/model-providers/callback",
        )
        params = dict(
            client_id=saved.get("client_id", DYNAMIC),
            ext_agent_host_id=row.host_id,
            state=pending["state"],
            nonce=pending["nonce"],
            redirect_uri=pending["redirect_uri"],
            response_type="code",
            resource=RESOURCE,
            scope="openid profile email offline_access resource.invoke " + PLAN,
            code_challenge_method="S256",
            code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("="),
        )
        if not saved:
            params["agent_name_hint"] = "Tracely"
        elif saved.get("email"):
            params["login_hint"] = saved["email"]
        row.pending = _save(pending)
        s.commit()
    return ISSUER + "/api/accounts/authorize?" + urlencode(params)


def _token(**values):
    try:
        response = httpx.post(TOKEN, data=dict(resource=RESOURCE, **values), timeout=12)
        response.raise_for_status()
        data = response.json()
        if (
            not isinstance(data, dict)
            or not data.get("access_token")
            or int(data.get("expires_in", 0)) <= 0
        ):
            raise ValueError
        return data
    except (httpx.HTTPError, ValueError, TypeError):
        raise ConnectionError("ChatGPT authorization failed. Reconnect in Settings.") from None


def _identity(encoded, client_id, nonce):
    try:
        keys = httpx.get(ISSUER + "/.well-known/jwks.json", timeout=10)
        keys.raise_for_status()
        key = jwt.PyJWKSet.from_dict(keys.json())[jwt.get_unverified_header(encoded)["kid"]]
        claims = jwt.decode(
            encoded,
            key.key,
            algorithms=["RS256"],
            issuer=ISSUER,
            audience=client_id,
            options={"require": ["exp", "sub", "nonce"]},
        )
        if not claims["sub"] or not secrets.compare_digest(claims["nonce"], nonce):
            raise ValueError
        return claims
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise ConnectionError("Could not verify the ChatGPT account.") from None


def _updated(saved, tokens):
    scopes = tokens.get("scope", saved.get("scope", ""))
    if not isinstance(scopes, str) or not {PLAN, "resource.invoke"} <= set(scopes.split()):
        raise ConnectionError("Allow ChatGPT plan usage when connecting your account.")
    return dict(
        saved,
        scope=scopes,
        access_token=tokens["access_token"],
        refresh_token=tokens.get("refresh_token") or saved.get("refresh_token"),
        id_token=tokens.get("id_token") or saved.get("id_token"),
        expires=time.time() + int(tokens["expires_in"]),
    )


def finish(project, user, state, code, client_id):
    with SyncSessionLocal() as s:
        row = _get(s, project, user, lock=True)
        pending = _read(row.pending) if row else {}
        if (
            not pending
            or not secrets.compare_digest(pending["state"], state)
            or pending["until"] < time.time()
        ):
            raise ConnectionError("Sign-in expired or belongs to another workspace. Start again.")
        saved = _read(row.credentials)
        row.pending = ""
        try:
            issued = saved.get("client_id") or client_id
            if not code or not issued or issued == DYNAMIC or (client_id and issued != client_id):
                raise ConnectionError("ChatGPT sign-in was cancelled or incomplete.")
            data = _token(
                grant_type="authorization_code",
                client_id=issued,
                code=code,
                code_verifier=pending["verifier"],
                redirect_uri=pending["redirect_uri"],
            )
            claims = _identity(data.get("id_token", ""), issued, pending["nonce"])
            if saved and saved["sub"] != claims["sub"]:
                raise ConnectionError(
                    "The ChatGPT account changed. Sign in to the original account."
                )
            identity = dict(client_id=issued, sub=claims["sub"], email=claims.get("email"))
            row.credentials = _save(_updated(identity, data))
        finally:
            # Consume a verified state even on denial or failed token exchange.
            s.commit()


def access(project, user):
    # Serialize refresh-token rotation across API processes.
    with SyncSessionLocal() as s:
        row = _get(s, project, user, lock=True)
        saved = _read(row.credentials) if row else {}
        if not saved.get("access_token"):
            raise ConnectionError("Connect your ChatGPT plan in Settings.")
        if saved["expires"] <= time.time() + 60:
            if not saved.get("refresh_token"):
                raise ConnectionError("Reconnect your ChatGPT plan in Settings.")
            data = _token(
                grant_type="refresh_token",
                client_id=saved["client_id"],
                refresh_token=saved["refresh_token"],
            )
            saved = _updated(saved, data)
            row.credentials = _save(saved)
            s.commit()
        return saved["access_token"]


def disconnect(project, user):
    with SyncSessionLocal() as s:
        row = _get(s, project, user, lock=True)
        if not row:
            return True
        saved = _read(row.credentials)
        revoked = not saved.get("access_token")
        if saved.get("refresh_token"):
            for attempt in range(2):
                try:
                    r = httpx.post(
                        ISSUER + "/api/accounts/oauth/revoke",
                        timeout=6,
                        data=dict(
                            client_id=saved["client_id"],
                            token=saved["refresh_token"],
                            token_type_hint="refresh_token",
                        ),
                    )
                    revoked = r.status_code == 200
                    if r.status_code < 500:
                        break
                except httpx.HTTPError:
                    pass
                if not attempt:
                    time.sleep(0.5)
        row.pending = ""
        row.credentials = _save({k: saved[k] for k in ("client_id", "sub")}) if saved else ""
        s.commit()
        return revoked
