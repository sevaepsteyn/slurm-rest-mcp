"""Thin async client for slurmrestd.

Read-only is enforced here, not by tool annotations: get()/get_path() only ever issue GET, and
the write methods (submit_job, cancel_job) refuse to run unless the server was started with
MCP_ENABLE_WRITE=1. There is no generic POST/DELETE.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

from .config import Config
from .identity import SlurmCredentials

log = logging.getLogger("slurm_rest_mcp")

SUPPORTED_VERSIONS = ("v0.0.45", "v0.0.44")  # newest first; fixtures/tests cover v0.0.45
_PATH_RE = re.compile(r"/(slurm|slurmdb|util)/v0\.0\.\d+/[A-Za-z0-9_.:/-]*")


def _safe_rel(path: str) -> bool:
    """No dot segments, percent-escapes or query/fragment: the path cannot leave its plugin root."""
    return not any(seg in (".", "..") for seg in path.split("/")) and not set(path) & set("%?#\\")


# Slurm error numbers whose text misleads (2010 is how slurmctld says "permission denied").
_ERROR_HINTS = {
    2010: "permission denied: Slurm lets you change only your own jobs unless you are a Slurm "
          "operator/admin, and only Slurm Administrators (AdminLevel=Admin) may change nodes",
    2180: "invalid state transition (e.g. resuming a node that is not drained or down)",
}


def _describe(e: dict) -> str:
    text = e.get("error") or e.get("description") or str(e)
    if e.get("description") and e.get("error") and e["description"] != e["error"]:
        text = f"{e['description']}: {e['error']}"
    hint = _ERROR_HINTS.get(e.get("error_number"))
    return f"{text} ({hint})" if hint else text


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
        if not _safe_rel(path):
            raise SlurmError(f"Invalid path {path!r}.")
        v = await self.version(user)
        return await self._checked(f"/{plugin}/{v}/{path.lstrip('/')}", user, params or {})

    async def get_path(self, full_path: str, user: str, params: dict[str, Any] | None = None) -> dict:
        """GET an explicit versioned path (admin escape hatch). Rejects anything not under a plugin root."""
        if not _PATH_RE.fullmatch(full_path) or not _safe_rel(full_path):
            raise SlurmError(
                f"Path {full_path!r} is not allowed. Use a versioned slurmrestd path such as "
                "/slurm/v0.0.45/nodes/ or /slurmdb/v0.0.45/qos/ (see slurm_api_search)."
            )
        return await self._checked(full_path, user, params or {})

    # ------------------------------------------------------------ writes (opt-in)

    def _require_write(self) -> None:
        if not self.cfg.enable_write:
            raise SlurmError("Write operations are disabled on this server (MCP_ENABLE_WRITE is not set).")

    async def submit_job(self, user: str, script: str, job: dict) -> dict:
        self._require_write()
        v = await self.version(user)
        return await self._checked(f"/slurm/{v}/job/submit", user, {}, method="POST",
                                   body={"script": script, "job": job})

    async def cancel_job(self, user: str, job_id: str) -> dict:
        self._require_write()
        if not re.fullmatch(r"\d+(_\d+)?", job_id):
            raise SlurmError(f"Invalid job id {job_id!r}.")
        v = await self.version(user)
        data = await self._checked(f"/slurm/{v}/job/{job_id}", user, {}, method="DELETE")
        # slurmrestd 26.05 reports a refused signal (e.g. another user's job) as HTTP 200 with an empty
        # "errors" list and the real result per job in status[].error; checking errors alone reports
        # a false success.
        failed = [s["error"] for s in data.get("status") or []
                  if (s.get("error") or {}).get("code") not in (None, 0)]
        if failed:
            msg = "; ".join(f.get("message") or f.get("string") or str(f) for f in failed)
            raise SlurmError(msg, errors=failed)
        return data

    async def update_job(self, user: str, job_id: str, fields: dict) -> dict:
        """POST /slurm/{v}/job/{id}: hold/release and job modifications (like scontrol update job)."""
        self._require_write()
        if not re.fullmatch(r"\d+(_\d+)?", job_id):
            raise SlurmError(f"Invalid job id {job_id!r}.")
        v = await self.version(user)
        return await self._checked(f"/slurm/{v}/job/{job_id}", user, {}, method="POST", body=fields)

    async def update_node(self, user: str, name: str, fields: dict) -> dict:
        """POST /slurm/{v}/node/{name}: drain/resume (like scontrol update nodename=...)."""
        self._require_write()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name):
            raise SlurmError(f"Invalid node name {name!r}.")
        v = await self.version(user)
        return await self._checked(f"/slurm/{v}/node/{name}", user, {}, method="POST", body=fields)

    # ------------------------------------------------------------ plumbing

    async def _checked(self, path: str, user: str, params: dict, method: str = "GET", body: dict | None = None) -> dict:
        data = await self._raw_get(path, user, params, method=method, body=body)
        errors = data.get("errors") or []
        if errors:
            msgs = "; ".join(_describe(e) for e in errors)
            if any(e.get("error_number") == 2017 for e in errors):  # ESLURM_INVALID_JOB_ID
                raise NotFound(msgs, errors=errors)
            raise SlurmError(f"slurmrestd reported: {msgs}", errors=errors)
        return data

    async def _raw_get(self, path: str, user: str, params: dict, method: str = "GET", body: dict | None = None) -> dict:
        params = {k: v for k, v in params.items() if v not in (None, "")}
        for attempt in (0, 1):
            headers = self.creds.headers(user, force_refresh=attempt == 1)
            try:
                if method == "GET":
                    r = await self._http.get(path, params=params, headers=headers)
                else:
                    r = await self._http.request(method, path, params=params, headers=headers, json=body)
            except httpx.HTTPError as e:
                log.warning("slurmrestd at %s unreachable: %r", self.cfg.rest_url, e)
                raise SlurmError(f"Cannot reach slurmrestd ({e.__class__.__name__}). "
                                 "The cluster's REST API may be down; try again shortly.") from e
            if r.status_code in (401, 511) and attempt == 0 and method == "GET":  # never replay writes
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
