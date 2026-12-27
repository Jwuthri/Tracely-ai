"""Explicit per-workspace registry of operator-managed, isolated decision services."""

import json

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from tracely.config import settings
from tracely.infrastructure.net import assert_public_url


class Endpoint(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    url: str
    token: SecretStr = Field(min_length=1)
    max_usd: float = Field(gt=0, le=2, allow_inf_nan=False)

    def decide(self, messages, role):
        url = httpx.URL(self.url)
        if url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment:
            raise ValueError("Require a sandbox HTTPS endpoint")
        assert_public_url(str(url))
        with httpx.stream(
            "POST",
            url,
            follow_redirects=False,
            timeout=25,
            trust_env=False,
            headers={"Authorization": "Bearer " + self.token.get_secret_value()},
            json={"messages": messages, "role": role, "simulation": True, "max_usd": self.max_usd},
        ) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 16384:
                    raise ValueError("Decision exceeded 16 KB")
        return {"content": data.decode("utf-8")}


def resolve(project, model):
    registry = json.loads(settings.team_sandboxes.get_secret_value() or "{}")
    return Endpoint.model_validate(registry[project][model.removeprefix("sandbox/")])
