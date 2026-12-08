"""Human confirmation for actions that change the cluster.

Two layers, strongest first:
1. MCP elicitation: if the client advertises it, the server asks the human directly
   ("Submit this job?") and acts only on an explicit accept. On 2025-11-25 connections this is
   a server-to-client request; on 2026-07-28 connections it is a multi-round-trip
   InputRequiredResult whose answer is bound to the exact request via sealed request_state.
2. Confirmation token: otherwise the first call returns a preview plus a short-lived,
   HMAC-signed token bound to (Slurm user, action, exact payload). Only a second call
   with that token acts. This forces a visible preview step and makes the confirmed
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
import time
from typing import Any

log = logging.getLogger("slurm_rest_mcp")

TOKEN_TTL = 300  # seconds


class Confirmer:
    def __init__(self, key: bytes | None = None):
        # Derive from the cluster JWT key when present so tokens survive restarts/replicas;
        # otherwise per-process random (tokens die with the process; fine for one replica).
        self._key = hashlib.sha256(b"slurm-rest-mcp/confirm\0" + key).digest() if key else secrets.token_bytes(32)

    @staticmethod
    def digest(payload: Any) -> str:
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def mint(self, user: str, action: str, payload: Any, now: float | None = None) -> str:
        exp = int((now or time.time()) + TOKEN_TTL)
        msg = f"{user}\0{action}\0{self.digest(payload)}\0{exp}".encode()
        sig = base64.urlsafe_b64encode(hmac.new(self._key, msg, hashlib.sha256).digest()).decode().rstrip("=")
        return f"{exp}.{sig}"

    def check(self, token: str, user: str, action: str, payload: Any, now: float | None = None) -> str | None:
        """None if valid, else a reason the model can relay."""
        try:
            exp_s, _sig = token.split(".", 1)
            exp = int(exp_s)
        except ValueError:
            return "Malformed confirm_token."
        if (now or time.time()) > exp:
            return "confirm_token expired (5 minutes). Call again without it to get a fresh preview."
        expected = self.mint(user, action, payload, now=exp - TOKEN_TTL)
        if not hmac.compare_digest(expected, token):
            return ("confirm_token does not match this exact request (different job, script, user or action). "
                    "Call again without confirm_token to preview the request as it is now.")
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

    Returns True/False for an answer, None when elicitation is unavailable (use the token
    flow), or an InputRequiredResult the tool must return as-is (2026-07-28 protocol: the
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
        return action == "accept" and bool((content or {}).get("value"))
    try:
        res = await ctx.elicit(message, response_type=bool, response_title="Proceed?")
    except Exception as e:  # stateless transport without a back-channel, client error...
        log.info("elicitation unavailable (%s: %s); falling back to confirm_token", type(e).__name__, e)
        return None
    return getattr(res, "action", None) == "accept" and bool(getattr(res, "data", False))
