"""Who is calling (inbound auth) and how we prove it to Slurm (upstream credentials).

Inbound: MCP clients authenticate to *this* server (hashed API tokens, or OIDC JWTs).
Upstream: this server authenticates to slurmrestd as the caller's Slurm user. The client's
token is never forwarded to slurmrestd (MCP authorization spec: no token passthrough).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any

import jwt as pyjwt
from fastmcp.server.auth import AccessToken, TokenVerifier

from .config import SCOPE_ADMIN, SCOPE_READ, SCOPE_WRITE, Config


@dataclass(frozen=True)
class Caller:
    slurm_user: str
    scopes: frozenset[str]
    client: str = "local"

    @property
    def is_admin(self) -> bool:
        return SCOPE_ADMIN in self.scopes

    @property
    def can_write(self) -> bool:
        return SCOPE_WRITE in self.scopes


# ---------------------------------------------------------------- inbound


class HashedTokenVerifier(TokenVerifier):
    """Static API tokens, stored only as SHA-256 hashes. Fine for a lab or a small team;
    use OIDC for anything shared widely."""

    def __init__(self, entries: list[dict], base_url: str | None = None):
        super().__init__(base_url=base_url)
        self._entries = []
        for e in entries:
            if not {"sha256", "slurm_user"} <= e.keys():
                raise SystemExit("each MCP_TOKENS_FILE entry needs sha256 and slurm_user")
            self._entries.append(e)

    @classmethod
    def from_file(cls, path: str, base_url: str | None = None) -> HashedTokenVerifier:
        with open(path) as f:
            return cls(json.load(f), base_url=base_url)

    async def verify_token(self, token: str) -> AccessToken | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        for e in self._entries:
            if hmac.compare_digest(digest, e["sha256"]):
                return AccessToken(
                    token=token,
                    client_id=e.get("name", e["slurm_user"]),
                    scopes=e.get("scopes", [SCOPE_READ]),
                    expires_at=None,
                    claims={"slurm_user": e["slurm_user"]},
                )
        return None


def build_auth(cfg: Config):
    """Return a FastMCP auth provider for cfg.auth, or None."""
    if cfg.auth == "none":
        return None
    if cfg.auth == "tokens":
        return HashedTokenVerifier.from_file(cfg.tokens_file, base_url=cfg.base_url)
    # oidc: validate IdP-issued JWTs and advertise the IdP in protected-resource metadata (RFC 9728)
    from fastmcp.server.auth import RemoteAuthProvider
    from fastmcp.server.auth.providers.jwt import JWTVerifier

    verifier = JWTVerifier(jwks_uri=cfg.oidc_jwks_uri, issuer=cfg.oidc_issuer, audience=cfg.oidc_audience)
    return RemoteAuthProvider(
        token_verifier=verifier,
        authorization_servers=[cfg.oidc_issuer],
        base_url=cfg.base_url or "http://localhost:8000",
        scopes_supported=[SCOPE_READ, SCOPE_WRITE, SCOPE_ADMIN],
        resource_name="Slurm",
    )


_USER_RE = re.compile(r"[a-z_][a-z0-9_.-]{0,31}")


def checked_user(cfg: Config, user: Any) -> str:
    """A Slurm user name safe to mint a token for: POSIX-style and not on the deny list."""
    name = str(user or "")
    if not _USER_RE.fullmatch(name):
        raise PermissionError(f"{name[:40]!r} is not a valid Slurm user name")
    if name in cfg.denied_users:
        raise PermissionError(f"this server does not act as Slurm user {name!r}")
    return name


def caller_from_token(cfg: Config, token: AccessToken | None) -> Caller:
    if cfg.auth == "none":
        scopes = ({SCOPE_READ} | ({SCOPE_ADMIN} if cfg.local_admin else set())
                  | ({SCOPE_WRITE} if cfg.enable_write else set()))
        return Caller(checked_user(cfg, cfg.slurm_user), frozenset(scopes))
    if token is None:  # e.g. stdio with MCP_AUTH set: never fall back to a default identity
        raise PermissionError("no access token: this server requires authentication")
    claims = token.claims or {}
    # tokens mode stores the mapping as "slurm_user"; in OIDC mode only the configured claim counts,
    # so a user cannot pick their Slurm identity by adding a claim of their own.
    claim = "slurm_user" if cfg.auth == "tokens" else cfg.oidc_user_claim
    if not claims.get(claim):
        raise PermissionError(f"token has no {claim!r} claim to map to a Slurm user")
    return Caller(checked_user(cfg, claims[claim]), frozenset(token.scopes or []), client=token.client_id or "?")


# ---------------------------------------------------------------- upstream


def _jwt_exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp", 0))
    except Exception:
        return 0.0


class SlurmCredentials:
    """Produces X-SLURM-USER-NAME / X-SLURM-USER-TOKEN headers for a Slurm user."""

    LIFESPAN = 300  # seconds; minted tokens are short-lived and cached per user

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._key: bytes | None = None
        if cfg.jwt_key_file:
            with open(cfg.jwt_key_file, "rb") as f:
                self._key = f.read()
        self._cache: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    @property
    def key(self) -> bytes | None:
        return self._key

    @property
    def can_impersonate(self) -> bool:
        return self._key is not None

    def headers(self, user: str, force_refresh: bool = False) -> dict[str, str]:
        if not self.can_impersonate and user != self.cfg.slurm_user:
            raise PermissionError(f"configured with a fixed token for {self.cfg.slurm_user!r}; cannot act as {user!r}")
        if self.can_impersonate:
            checked_user(self.cfg, user)  # last line of defence before minting a token for any user
        with self._lock:
            tok, exp = self._cache.get(user, ("", 0.0))
            if force_refresh or time.time() > exp - 30:
                tok, exp = self._new_token(user)
                self._cache[user] = (tok, exp)
        return {"X-SLURM-USER-NAME": user, "X-SLURM-USER-TOKEN": tok}

    def _new_token(self, user: str) -> tuple[str, float]:
        now = int(time.time())
        if self._key is not None:
            # Same claims `scontrol token` produces: "sun" = Slurm user name.
            exp = now + self.LIFESPAN
            return pyjwt.encode({"iat": now, "exp": exp, "sun": user}, self._key, algorithm="HS256"), exp
        if self.cfg.jwt:
            return self.cfg.jwt, _jwt_exp(self.cfg.jwt) or now + 3600
        out = subprocess.run(shlex.split(self.cfg.jwt_cmd), capture_output=True, text=True, timeout=60, check=True)
        tok = out.stdout.strip().splitlines()[-1].removeprefix("SLURM_JWT=").strip()
        return tok, _jwt_exp(tok) or now + 600
