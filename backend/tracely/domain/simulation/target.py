"""Where one simulated run may be pointed, and whether it reached the commit it was asked about.

`tracely simulate --endpoint-url` lets CI aim a run at a pull request's preview deployment. The
caller holds only an ingest key, so the URL is untrusted: a leaked key must not turn the worker
into a proxy for other hosts, nor have the saved token posted to a host the attacker owns. A
signed-in user approves hosts per agent, and separately approves which of them may receive the
saved token and headers. Pure rules here; `simulation_service.endpoint_for_run` applies them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

# How an agent says which commit it serves: a response header, or a top-level response field.
REVISION_HEADER = "x-tracely-revision"
REVISION_FIELD = "tracely_revision"

MAX_HOST_RULES = 20

# Deliberately narrower than RFC 3986. No userinfo, backslash, fragment, control or non-ASCII
# character, so `urlsplit` and httpx cannot disagree about which host the request goes to.
_URL = re.compile(
    r"(https?)://([a-z0-9.-]+)(?::(\d{1,5}))?(/[^\s?#\\\"<>^`{|}]*)?(?:\?[^\s#\\\"<>^`{|}]*)?",
    re.I | re.A,
)
_RULE = re.compile(r"([a-z0-9.*-]+)(?::(\d{1,5}))?", re.A)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.A)
_SHA = re.compile(r"[0-9a-f]{7,64}", re.A)
_DEFAULT_PORT = {"http": 80, "https": 443}

# Domains under which anybody can get a name. ponytail: a hand-kept list, so a platform missing
# here is not recognised; switch to the Public Suffix List if that ever bites.
_SHARED = frozenset(
    """
    vercel.app now.sh vercel.dev netlify.app netlify.com netlify.live onrender.com railway.app
    fly.dev fly.io herokuapp.com herokussl.com pages.dev workers.dev r2.dev trycloudflare.com
    cloudflare.net run.app appspot.com web.app firebaseapp.com cloudfunctions.net googleapis.com
    googleusercontent.com hosted.app cloudshell.dev amazonaws.com amazonaws.com.cn awsapprunner.com
    amplifyapp.com cloudfront.net elasticbeanstalk.com on.aws aws.dev awsapps.com
    azurewebsites.net azurewebsites.us azurestaticapps.net azurecontainerapps.io azurecontainer.io
    azure-api.net azureedge.net azurefd.net cloudapp.net azure.com windows.net trafficmanager.net
    github.io github.dev githubpreview.dev githubusercontent.com gitlab.io gitpod.io bitbucket.io
    ngrok.io ngrok.app ngrok.dev ngrok-free.app ngrok-free.dev loca.lt localtunnel.me serveo.net
    ts.net tailscale.net devtunnels.ms visualstudio.com ondigitalocean.app digitaloceanspaces.com
    surge.sh render.com koyeb.app northflank.app code.run zeabur.app sevalla.app sevalla.page
    kinsta.app kinsta.page deno.dev deno.net val.run web.val.run modal.run modal.host hf.space
    replit.app replit.dev repl.co repl.run glitch.me codesandbox.io csb.app stackblitz.io
    webcontainer.io lovable.app lovableproject.com bolt.host bolt.new v0.app v0.dev streamlit.app
    gradio.live gradio.app runpod.net proxy.runpod.net beam.cloud baseten.co replicate.delivery
    supabase.co supabase.in convex.site convex.cloud nhost.run neon.tech appwrite.network
    appwrite.global pythonanywhere.com platform.sh platformsh.site upsun.app clever-cloud.com
    cleverapps.io scalingo.io gigalixirapp.com back4app.io cyclic.app qovery.io porter.run
    aptible.in encr.app genez.io tunnelmole.net localhost.run lhr.life pinggy.link pinggy.io
    nip.io sslip.io xip.io traefik.me duckdns.org no-ip.org ddns.net hopto.org dyndns.org
    oraclecloud.com oraclecloudapps.com ibm.com appdomain.cloud mybluemix.net cloud.sap
    openshiftapps.com openshift.com ondemand.com force.com salesforce-sites.com
    edgecompute.app fastly.net global.ssl.fastly.net b-cdn.net bunny.run
    """.split()
)
# `co.uk`, `com.au`, …: a registry suffix, never one owner's domain.
_REGISTRY_SECOND_LEVEL = frozenset("ac co com edu gob gov gouv mil ne net nom or org go sch".split())


class TargetNotAllowed(ValueError):
    """The run may not be pointed at this URL."""


def _valid_host(host: str) -> bool:
    return len(host) <= 253 and all(_LABEL.fullmatch(label) for label in host.split("."))


def clean_host_rule(raw: object) -> dict:
    """One approved-host rule as stored: `{"host": "pr-*.acme.dev", "credentials": bool}`.

    Raises ValueError with a message for the person typing it. A `*` stands for part or all of
    the FIRST label and never crosses a dot.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("host"), str):
        raise ValueError("each approved host must be an object with a host")
    credentials = raw.get("credentials", False)
    if not isinstance(credentials, bool):
        raise ValueError("credentials must be true or false")
    pattern = raw["host"].strip().lower()
    match = _RULE.fullmatch(pattern)
    if not match or (match[2] and not 0 < int(match[2]) < 65536):
        raise ValueError(f"{pattern[:100]!r} is not a host. Write it without https:// or a path")
    host = match[1]
    first, _, base = host.partition(".")
    if first.count("*") > 1 or "*" in base:
        raise ValueError(f"{pattern!r}: use one * and only in the first part of the host")
    if not _valid_host(host.replace("*", "x")):
        raise ValueError(f"{pattern!r} is not a valid host")
    if "*" in first:
        _check_wildcard(pattern, first, base, credentials)
    return {"host": pattern, "credentials": credentials}


def _check_wildcard(pattern: str, first: str, base: str, credentials: bool) -> None:
    labels = base.split(".")
    registry = len(labels) == 2 and len(labels[1]) == 2 and labels[0] in _REGISTRY_SECOND_LEVEL
    if len(labels) < 2 or labels[-1].isdigit() or registry:
        raise ValueError(f"{pattern!r} is too broad: it covers domains you don't own")
    if not any(base == p or base.endswith("." + p) for p in _SHARED):
        return
    if len(re.sub(r"[^a-z0-9]", "", first)) < 4:
        raise ValueError(
            f"{pattern!r} is too broad: {base} is shared, so it covers other people's "
            "deployments. Include your project or team name, such as my-agent-*-my-team." + base
        )
    if credentials:
        # Anybody can register a name that fits `my-agent-*-my-team.vercel.app`.
        raise ValueError(
            f"{pattern!r} can't receive credentials: anyone can register a matching name on "
            f"{base}. Use an exact host, or a wildcard on a domain you own"
        )


def _rule_matches(pattern: str, host: str, port: int, scheme: str) -> bool:
    name, _, rule_port = pattern.partition(":")
    if port != (int(rule_port) if rule_port else _DEFAULT_PORT[scheme]):
        return False
    return re.fullmatch(re.escape(name).replace(r"\*", "[a-z0-9-]+"), host) is not None


def authorize_target(url: str, saved_url: str, rules: Iterable[dict] | None) -> bool:
    """Whether `url` may receive the saved credentials. Raises `TargetNotAllowed` when the run may
    not call it at all.

    The saved endpoint's own host and port are always approved. Its credentials go along without
    further approval only on the saved path: the caller reads the replies, so a free choice of
    path would let an ingest key use the token against the rest of that API.
    """
    match = _URL.fullmatch(url) if len(url) <= 1000 else None
    if not match or not _valid_host(match[2].lower()):
        raise TargetNotAllowed(
            "endpoint_url must be a plain http(s) URL, with no user name, password or fragment"
        )
    scheme, host, path = match[1].lower(), match[2].lower(), match[4] or "/"
    port = int(match[3]) if match[3] else _DEFAULT_PORT[scheme]
    if not 0 < port < 65536:
        raise TargetNotAllowed("endpoint_url has an invalid port")

    saved = urlsplit(saved_url.strip())
    saved_scheme = saved.scheme.lower()
    saved_port = saved.port or _DEFAULT_PORT.get(saved_scheme)
    own_host = host == (saved.hostname or "") and (
        port == saved_port
        or (port == _DEFAULT_PORT[scheme] and saved_port == _DEFAULT_PORT.get(saved_scheme))
    )
    matching = [r for r in rules or [] if _rule_matches(r["host"], host, port, scheme)]
    if not own_host and not matching:
        where = host if port == _DEFAULT_PORT[scheme] else f"{host}:{port}"
        raise TargetNotAllowed(
            f"{where} is not approved for this agent. A signed-in user can approve it under "
            "Scenarios → Agent endpoint → Preview hosts"
        )
    if scheme != "https" and saved_scheme != "http":
        return False  # never downgrade a token that is normally sent over TLS
    return any(r["credentials"] for r in matching) or (own_host and path == (saved.path or "/"))


def display_url(url: str) -> str:
    """Without the query string, which is where deployment-protection secrets travel."""
    return url.partition("?")[0]


def reported_revision(headers, body: object) -> str:
    """The commit a response names, or "" when it names none (a value that is not a commit SHA,
    such as `unknown`, names none)."""
    value = headers.get(REVISION_HEADER) or (
        body.get(REVISION_FIELD) if isinstance(body, dict) else ""
    )
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if _SHA.fullmatch(value) else ""


def check_revision(git_ref: str, reported: Iterable[str]) -> tuple[str, str]:
    """`(check, served)`: VERIFIED, MISMATCH or UNVERIFIED, and the commit the agent named.

    One differing answer is a MISMATCH. VERIFIED needs every answer to name the commit: an agent
    that says it only sometimes may be two deployments behind one URL. Short SHAs match by prefix.
    An empty `git_ref` asks about no commit, so there is no check ("").
    """
    ref = (git_ref or "").strip().lower()
    if not ref:
        return "", ""
    answers = list(reported)
    named = sorted({a for a in answers if a}, key=len, reverse=True)
    if not _SHA.fullmatch(ref):  # a branch name cannot be compared with a commit
        return "UNVERIFIED", named[0] if named else ""
    wrong = [a for a in named if not (a.startswith(ref) or ref.startswith(a))]
    if wrong:
        return "MISMATCH", wrong[0]
    if named and all(answers):
        return "VERIFIED", named[0]
    return "UNVERIFIED", named[0] if named else ""
