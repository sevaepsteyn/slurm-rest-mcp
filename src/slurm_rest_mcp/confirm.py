"""Human confirmation for actions that change the cluster.

Two layers, strongest first:
1. MCP elicitation: if the client advertises it, the server asks the human directly
   ("Submit this job?") and acts only on an explicit accept. On 2025-11-25 connections this is
   a server-to-client request; on 2026-07-28 connections it is a multi-round-trip
   InputRequiredResult whose answer is bound to the exact request via sealed request_state.
2. Confirmation token: otherwise the first call returns a preview plus a short-lived,
   HMAC-signed, single-use token bound to (Slurm user, action, exact payload). Only a second
   call with that token acts, once. This forces a visible preview step and makes the confirmed
   request tamper-proof, but a model *could* call twice without asking, so it relies on
   the client's own tool-approval prompt (write tools are annotated non-read-only) and on
   the instruction to show the preview to the user. It is not proof of human consent.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from typing import Any

log = logging.getLogger("slurm_rest_mcp")

TOKEN_TTL = 300  # seconds


class Confirmer:
    def __init__(self, key: bytes | None = None):
        # Derive from the cluster JWT key when present so tokens survive restarts/replicas;
        # otherwise per-process random (tokens die with the process; fine for one replica).
        self._key = hashlib.sha256(b"slurm-rest-mcp/confirm\0" + key).digest() if key else secrets.token_bytes(32)
        # Spent nonces, kept until their token expires. In memory, so single-use holds per replica
        # (the k8s example runs one replica).
        self._used: dict[str, int] = {}
        self._lock = threading.Lock()

    @staticmethod
    def digest(payload: Any) -> str:
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _sig(self, user: str, action: str, payload: Any, exp: int, nonce: str) -> str:
        msg = f"{user}\0{action}\0{self.digest(payload)}\0{exp}\0{nonce}".encode()
        return base64.urlsafe_b64encode(hmac.new(self._key, msg, hashlib.sha256).digest()).decode().rstrip("=")

    def mint(self, user: str, action: str, payload: Any, now: float | None = None) -> str:
        exp = int((now or time.time()) + TOKEN_TTL)
        nonce = secrets.token_urlsafe(12)
        return f"{exp}.{nonce}.{self._sig(user, action, payload, exp, nonce)}"

    def check(self, token: str, user: str, action: str, payload: Any, now: float | None = None) -> str | None:
        """None if valid (and the token is now spent), else a reason the model can relay.
        Tokens are single-use: one approval performs the action once."""
        now = now or time.time()
        try:
            exp_s, nonce, sig = token.split(".", 2)
            exp = int(exp_s)
        except ValueError:
            return "Malformed confirm_token."
        if now > exp:
            return "confirm_token expired (5 minutes). Call again without it to get a fresh preview."
        if not hmac.compare_digest(self._sig(user, action, payload, exp, nonce), sig):
            return ("confirm_token does not match this exact request (different job, script, user or action). "
                    "Call again without confirm_token to preview the request as it is now.")
        with self._lock:
            self._used = {n: e for n, e in self._used.items() if e >= now}  # forget expired nonces
            if nonce in self._used:
                return ("confirm_token was already used; each approval performs the action once. "
                        "Call again without confirm_token for a new preview.")
            self._used[nonce] = exp
        return None


def client_supports_elicitation(ctx) -> bool:
    try:
        caps = ctx.session.client_params.capabilities
        return getattr(caps, "elicitation", None) is not None
    except Exception:
        return False


def _is_modern(ctx) -> bool:
    try:
        return bool(ctx._is_modern_protocol())
    except Exception:
        return False


_KEY = "confirm"
_SCHEMA = {"type": "object", "required": ["value"],
           "properties": {"value": {"type": "boolean", "title": "Proceed?"}}}


async def ask_human(ctx, message: str, payload_digest: str):
    """Ask the human to confirm.

    Returns True/False for an answer, None when elicitation is unavailable or the prompt was dismissed
    without an answer (use the token flow), or an InputRequiredResult the tool must return as-is (2026-07-28 protocol: the
    client asks the human and retries the call with the answer; see SEP-2322).
    """
    if ctx is None or not client_supports_elicitation(ctx):
        return None
    if _is_modern(ctx):
        import mcp_types

        answer = (ctx.input_responses or {}).get(_KEY)
        if answer is None or ctx.request_state != payload_digest:
            # First round, or the answer belongs to a different request: ask (again).
            return mcp_types.InputRequiredResult(
                input_requests={_KEY: mcp_types.ElicitRequest(
                    params=mcp_types.ElicitRequestFormParams(message=message, requested_schema=_SCHEMA))},
                request_state=payload_digest,  # sealed by FastMCP; binds the answer to this exact request
            )
        action = getattr(answer, "action", None) or (answer.get("action") if isinstance(answer, dict) else None)
        content = getattr(answer, "content", None) if not isinstance(answer, dict) else answer.get("content")
        log.info("confirmation answer action=%s content=%s", action, json.dumps(content, default=str))
        return _verdict(action, (content or {}).get("value"))
    try:
        res = await ctx.elicit(message, response_type=bool, response_title="Proceed?")
    except Exception as e:  # stateless transport without a back-channel, client error...
        log.info("elicitation unavailable (%s: %s); falling back to confirm_token", type(e).__name__, e)
        return None
    log.info("confirmation answer action=%s data=%s", getattr(res, "action", None), getattr(res, "data", None))
    return _verdict(getattr(res, "action", None), getattr(res, "data", None))


def _verdict(action: str | None, value) -> bool | None:
    """accept+true -> True; an explicit no (decline, or accept+false) -> False; cancel (dismissed, or a
    client with no one to ask, e.g. headless) -> None, so the caller falls back to the preview/token flow
    and the user can still decide in the conversation."""
    if action == "accept":
        return bool(value)
    if action == "decline":
        return False
    return None
