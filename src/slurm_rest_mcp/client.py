"""Thin async client for slurmrestd. GET-only: read-only is enforced here, not by tool annotations."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

from .config import Config
from .identity import SlurmCredentials

SUPPORTED_VERSIONS = ("v0.0.45", "v0.0.44")  # newest first; fixtures/tests cover v0.0.45
_PATH_RE = re.compile(r"^/(slurm|slurmdb|util)/v0\.0\.\d+/[A-Za-z0-9_./{}%:-]*$")


class SlurmError(Exception):
    """A slurmrestd error, phrased so a model (or person) can act on it."""

    def __init__(self, message: str, status: int | None = None, errors: list | None = None):
        super().__init__(message)
        self.status = status
        self.errors = errors or []


class NotFound(SlurmError):
    pass


class SlurmClient:
    def __init__(self, cfg: Config, creds: SlurmCredentials, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self.creds = creds
        self._http = httpx.AsyncClient(base_url=cfg.rest_url, timeout=cfg.timeout, transport=transport)
        self._version: str | None = None if cfg.api_version == "auto" else cfg.api_version
        self._spec: dict | None = None
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------ discovery

    async def spec(self, user: str) -> dict:
        async with self._lock:
            if self._spec is None:
                self._spec = await self._raw_get("/openapi/v3", user, {})
            return self._spec

    async def version(self, user: str) -> str:
        if self._version:
            return self._version
        spec = await self.spec(user)
        offered = {p.split("/")[2] for p in spec.get("paths", {}) if p.count("/") > 2}
        for v in SUPPORTED_VERSIONS:
            if v in offered:
                self._version = v
                return v
        raise SlurmError(
            f"slurmrestd offers API versions {sorted(offered)}, none of which this server supports "
            f"({', '.join(SUPPORTED_VERSIONS)}). Set SLURM_REST_API_VERSION to override."
        )

    # ------------------------------------------------------------ requests

    async def get(self, plugin: str, path: str, user: str, params: dict[str, Any] | None = None) -> dict:
        """GET /{plugin}/{version}/{path}, e.g. get("slurm", "jobs/", user)."""
        v = await self.version(user)
        return await self._checked(f"/{plugin}/{v}/{path.lstrip('/')}", user, params or {})

    async def get_path(self, full_path: str, user: str, params: dict[str, Any] | None = None) -> dict:
        """GET an explicit versioned path (admin escape hatch). Rejects anything not under a plugin root."""
        if not _PATH_RE.match(full_path) or ".." in full_path:
            raise SlurmError(
                f"Path {full_path!r} is not allowed. Use a versioned slurmrestd path such as "
                "/slurm/v0.0.45/nodes/ or /slurmdb/v0.0.45/qos/ (see slurm_api_search)."
            )
        return await self._checked(full_path, user, params or {})

    async def _checked(self, path: str, user: str, params: dict) -> dict:
        data = await self._raw_get(path, user, params)
        errors = data.get("errors") or []
        if errors:
            msgs = "; ".join(e.get("description") or e.get("error") or str(e) for e in errors)
            if any(e.get("error_number") == 2017 for e in errors):  # ESLURM_INVALID_JOB_ID
                raise NotFound(msgs, errors=errors)
            raise SlurmError(f"slurmrestd reported: {msgs}", errors=errors)
        return data

    async def _raw_get(self, path: str, user: str, params: dict) -> dict:
        params = {k: v for k, v in params.items() if v not in (None, "")}
        for attempt in (0, 1):
            headers = self.creds.headers(user, force_refresh=attempt == 1)
            try:
                r = await self._http.get(path, params=params, headers=headers)
            except httpx.HTTPError as e:
                raise SlurmError(f"Cannot reach slurmrestd at {self.cfg.rest_url}: {e.__class__.__name__}: {e}") from e
            if r.status_code in (401, 511) and attempt == 0:
                continue  # token expired or rotated: mint/fetch a fresh one once
            break
        if r.status_code in (401, 511):
            raise SlurmError(
                f"slurmrestd rejected the credentials for Slurm user {user!r} (HTTP {r.status_code}). "
                "The JWT key or token is wrong or expired.",
                status=r.status_code,
            )
        try:
            data = r.json()
        except ValueError:
            raise SlurmError(
                f"slurmrestd returned HTTP {r.status_code} with a non-JSON body for {path}. "
                "This usually means a malformed query parameter (e.g. a time format slurmrestd cannot parse).",
                status=r.status_code,
            ) from None
        if r.status_code == 404:
            raise NotFound(
                "; ".join(e.get("description", "") for e in data.get("errors", [])) or f"{path} not found",
                status=404,
                errors=data.get("errors"),
            )
        if r.status_code >= 400 and not data.get("errors"):
            raise SlurmError(f"slurmrestd returned HTTP {r.status_code} for {path}", status=r.status_code)
        return data
