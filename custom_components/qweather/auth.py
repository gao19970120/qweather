"""QWeather request authentication; no credential values in errors or logs."""
from __future__ import annotations

import base64
import json
import re
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

AUTH_TYPE = "auth_type"
JWT = "jwt"
API_KEY = "api_key"
JWT_FIELDS = ("jwt_developer_id", "jwt_project_id", "jwt_key_id", "jwt_private_key")
SECRET_FIELDS = ("api_key", "jwt_private_key")


class InvalidHostError(ValueError):
    """A malformed or unsupported QWeather API host."""


def normalize_host(value: str) -> str:
    host = str(value or "").strip().lower()
    try:
        parsed = urlsplit("https://" + host)
        invalid = (parsed.netloc != host or parsed.path or parsed.query or parsed.fragment
                   or parsed.username or parsed.password or parsed.port)
    except ValueError:
        raise InvalidHostError("Invalid QWeather API host") from None
    labels = host.split(".")
    if invalid or len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels):
        raise InvalidHostError("Invalid QWeather API host")
    if host not in {"api.qweather.com", "devapi.qweather.com", "geoapi.qweather.com"} and not host.endswith(".qweatherapi.com"):
        raise InvalidHostError("Use the QWeather API host assigned in the console")
    return host


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class AuthProvider:
    def __init__(self, config: dict, *, clock=time.time):
        self.mode = config.get(AUTH_TYPE) or API_KEY
        self._clock = clock
        self._token = None
        self._expires = 0
        if self.mode == API_KEY:
            self._api_key = str(config.get(API_KEY) or "").strip()
            if not self._api_key:
                raise ValueError("Missing API key")
        elif self.mode == JWT:
            values = [str(config.get(k) or "").strip() for k in JWT_FIELDS]
            if not all(values):
                raise ValueError("Incomplete JWT credentials")
            self._developer, self._project, self._kid, pem = values
            try:
                self._key = serialization.load_pem_private_key(pem.encode(), password=None)
            except (TypeError, ValueError):
                raise ValueError("Invalid Ed25519 private key") from None
            if not isinstance(self._key, Ed25519PrivateKey):
                raise ValueError("JWT requires an Ed25519 private key")
        else:
            raise ValueError("Unknown authentication type")

    def headers(self) -> dict[str, str]:
        if self.mode == API_KEY:
            return {"X-QW-Api-Key": self._api_key}
        now = int(self._clock())
        if self._token is None or now >= self._expires - 60 or now < self._issued_at:
            self._issued_at = now - 30
            self._expires = self._issued_at + 900
            header = {"alg": "EdDSA", "kid": self._kid}
            payload = {"iss": self._developer, "sub": self._project, "iat": self._issued_at, "exp": self._expires}
            encoded = ".".join(_b64(json.dumps(obj, separators=(",", ":")).encode()) for obj in (header, payload))
            self._token = encoded + "." + _b64(self._key.sign(encoded.encode("ascii")))
        return {"Authorization": "Bearer " + self._token}


def merge_auth(previous: dict, entered: dict) -> dict:
    """Blank secret inputs preserve the existing secret in the chosen mode only."""
    previous_mode = previous.get(AUTH_TYPE) or API_KEY
    mode = entered.get(AUTH_TYPE) or previous_mode
    merged = dict(previous)
    if previous_mode != mode:
        for field in (API_KEY, *JWT_FIELDS):
            merged.pop(field, None)
    merged.update(entered)
    merged[AUTH_TYPE] = mode
    for field in SECRET_FIELDS:
        if not entered.get(field) and previous.get(field) and previous_mode == mode:
            merged[field] = previous[field]
    if mode == JWT:
        merged.pop(API_KEY, None)
    else:
        for field in JWT_FIELDS:
            merged.pop(field, None)
    merged["host"] = normalize_host(merged.get("host"))
    AuthProvider(merged)
    return merged
