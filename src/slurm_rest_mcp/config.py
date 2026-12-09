"""Configuration, from environment variables (12-factor; maps cleanly onto a k8s Deployment).

Upstream (how this server talks to slurmrestd):
  SLURM_REST_URL            slurmrestd base URL, e.g. http://slurm-restapi:6820       (required)
  SLURM_REST_API_VERSION    "auto" (default) or e.g. "v0.0.45"
  SLURM_JWT_KEY_FILE        HS256 key slurmctld uses (AuthAltParameters=jwt_key=...). When set, the
                            server mints a short-lived token per request *for the caller's Slurm user*.
                            Treat this server as privileged: that key can impersonate any user.
  SLURM_JWT                 Alternative: a fixed token (`scontrol token`), single identity.
  SLURM_JWT_CMD             Alternative: a command printing a token (SLURM_JWT=... or bare); re-run on expiry.
  SLURM_USER                Slurm user for SLURM_JWT/SLURM_JWT_CMD, and the default identity when
                            inbound auth is off (stdio). Default: $USER (never root).

Inbound (who may call this server):
  MCP_AUTH                  "none" (stdio/dev only), "tokens", or "oidc".
  MCP_TOKENS_FILE           tokens mode: JSON list of {"sha256": "...", "slurm_user": "...",
                            "scopes": ["slurm:read", "slurm:admin"], "name": "laptop"}. Only hashes are stored.
  MCP_OIDC_ISSUER / MCP_OIDC_JWKS_URI / MCP_OIDC_AUDIENCE / MCP_OIDC_USER_CLAIM (default preferred_username)
                            oidc mode: validate JWTs from an IdP; the claim names the Slurm user.
  MCP_BASE_URL              Public URL of this server (for OAuth protected-resource metadata).
  MCP_ALLOWED_HOSTS         Comma-separated Host names clients use, besides localhost (always allowed).
                            Host/Origin checking (DNS-rebinding protection) is always on in HTTP mode.
  MCP_DENIED_USERS          Slurm users the server never acts as (default "root,slurm").
  MCP_INSECURE_NO_AUTH      "1" allows MCP_AUTH=none over HTTP on a non-loopback address. Don't.
  MCP_FORWARDED_ALLOW_IPS   Proxies trusted for X-Forwarded-* headers (default 127.0.0.1).
  MCP_LOCAL_ADMIN           auth=none only: "1" exposes admin tools to the local user.
  MCP_STATEFUL              "1" keeps MCP sessions in memory (single replica). Needed for elicitation with
                            2025-11-25 clients such as mcp-remote; 2026-07-28 clients confirm statelessly.
  MCP_ENABLE_WRITE          "1" registers the write tools (submit/cancel). Off by default. With inbound auth
                            callers also need the slurm:write scope.

Behaviour:
  SLURM_MCP_SITE            Site profile: "generic" (default) or "nersc".
  SLURM_MCP_TIMEOUT         HTTP timeout seconds (default 30).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

SCOPE_READ = "slurm:read"
SCOPE_ADMIN = "slurm:admin"
SCOPE_WRITE = "slurm:write"


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


@dataclass(frozen=True)
class Config:
    rest_url: str
    api_version: str = "auto"
    jwt_key_file: str | None = None
    jwt: str | None = None
    jwt_cmd: str | None = None
    slurm_user: str = "root"
    auth: str = "none"
    tokens_file: str | None = None
    oidc_issuer: str | None = None
    oidc_jwks_uri: str | None = None
    oidc_audience: str | None = None
    oidc_user_claim: str = "preferred_username"
    base_url: str | None = None
    allowed_hosts: list[str] = field(default_factory=list)
    local_admin: bool = False
    enable_write: bool = False
    stateful: bool = False
    denied_users: frozenset[str] = frozenset({"root", "slurm"})
    insecure_no_auth: bool = False
    forwarded_allow_ips: str = "127.0.0.1"
    site: str = "generic"
    timeout: float = 30.0

    @classmethod
    def from_env(cls) -> Config:
        url = _env("SLURM_REST_URL")
        if not url:
            raise SystemExit("SLURM_REST_URL is required (e.g. http://slurm-restapi:6820)")
        cfg = cls(
            rest_url=url.rstrip("/"),
            api_version=_env("SLURM_REST_API_VERSION", "auto"),
            jwt_key_file=_env("SLURM_JWT_KEY_FILE"),
            jwt=_env("SLURM_JWT"),
            jwt_cmd=_env("SLURM_JWT_CMD"),
            slurm_user=_env("SLURM_USER", _env("USER")) or "",
            auth=_env("MCP_AUTH", "none"),
            tokens_file=_env("MCP_TOKENS_FILE"),
            oidc_issuer=_env("MCP_OIDC_ISSUER"),
            oidc_jwks_uri=_env("MCP_OIDC_JWKS_URI"),
            oidc_audience=_env("MCP_OIDC_AUDIENCE"),
            oidc_user_claim=_env("MCP_OIDC_USER_CLAIM", "preferred_username"),
            base_url=_env("MCP_BASE_URL"),
            allowed_hosts=[h.strip() for h in (_env("MCP_ALLOWED_HOSTS", "") or "").split(",") if h.strip()],
            local_admin=_env("MCP_LOCAL_ADMIN", "0") == "1",
            enable_write=_env("MCP_ENABLE_WRITE", "0") == "1",
            stateful=_env("MCP_STATEFUL", "0") == "1",
            denied_users=frozenset(u.strip() for u in (_env("MCP_DENIED_USERS", "root,slurm") or "").split(",")
                                   if u.strip()),
            insecure_no_auth=_env("MCP_INSECURE_NO_AUTH", "0") == "1",
            forwarded_allow_ips=_env("MCP_FORWARDED_ALLOW_IPS", "127.0.0.1"),
            site=_env("SLURM_MCP_SITE", "generic"),
            timeout=float(_env("SLURM_MCP_TIMEOUT", "30")),
        )
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not (self.jwt_key_file or self.jwt or self.jwt_cmd):
            raise SystemExit("Set one of SLURM_JWT_KEY_FILE, SLURM_JWT or SLURM_JWT_CMD")
        if self.auth not in ("none", "tokens", "oidc"):
            raise SystemExit("MCP_AUTH must be none, tokens or oidc")
        if self.auth == "none" and not self.slurm_user:
            raise SystemExit("MCP_AUTH=none acts as one Slurm user: set SLURM_USER (or USER)")
        if self.auth == "none" and self.slurm_user in self.denied_users:
            raise SystemExit(f"Refusing to act as Slurm user {self.slurm_user!r} (MCP_DENIED_USERS)")
        if self.auth == "tokens" and not self.tokens_file:
            raise SystemExit("MCP_AUTH=tokens needs MCP_TOKENS_FILE")
        if self.auth == "oidc" and not (self.oidc_issuer and self.oidc_jwks_uri and self.oidc_audience):
            raise SystemExit("MCP_AUTH=oidc needs MCP_OIDC_ISSUER, MCP_OIDC_JWKS_URI and MCP_OIDC_AUDIENCE")
        if self.auth != "none" and not self.jwt_key_file:
            raise SystemExit(
                "Inbound auth maps callers to Slurm users, which needs SLURM_JWT_KEY_FILE to mint per-user "
                "tokens. A fixed SLURM_JWT would make every caller the same Slurm user."
            )
