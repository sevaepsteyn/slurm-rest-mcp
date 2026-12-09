"""CLI: `slurm-rest-mcp` (stdio, for local clients), `slurm-rest-mcp --http` (Streamable HTTP),
or `slurm-rest-mcp token ...` (create a client token for MCP_AUTH=tokens)."""

from __future__ import annotations

import argparse
import logging

from .config import Config
from .server import create_server


_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def build_http_app(mcp, cfg: Config):
    """Streamable HTTP app with Host/Origin checking always on (DNS-rebinding protection).
    localhost names are always accepted; MCP_ALLOWED_HOSTS adds the names remote clients use.
    (FastMCP leaves the check off by default, and allowed_hosts alone does not enable it.)"""
    return mcp.http_app(path="/mcp", stateless_http=not cfg.stateful, host_origin_protection=True,
                        allowed_hosts=cfg.allowed_hosts or None)


def check_http_exposure(cfg: Config, host: str) -> None:
    """Without inbound auth every caller is SLURM_USER; only allow that on loopback."""
    if cfg.auth == "none" and host not in _LOOPBACK and not cfg.insecure_no_auth:
        raise SystemExit(
            f"Refusing to serve MCP_AUTH=none on {host}: anyone who can reach it would act as Slurm user "
            f"{cfg.slurm_user!r}. Use MCP_AUTH=tokens or oidc, bind to 127.0.0.1, or set "
            "MCP_INSECURE_NO_AUTH=1 if something else in front of this server authenticates callers."
        )


def token_main(argv: list[str]) -> None:
    """`slurm-rest-mcp token --user alice --scopes read,write --name laptop`: print a new client token
    and the MCP_TOKENS_FILE entry that stores only its hash."""
    import hashlib
    import json
    import secrets

    ap = argparse.ArgumentParser(prog="slurm-rest-mcp token", description="Create a client token")
    ap.add_argument("--user", required=True, help="Slurm user the token acts as")
    ap.add_argument("--scopes", default="read", help="comma-separated: read, write, admin (default read)")
    ap.add_argument("--name", default="client", help="label for logs, e.g. 'alice-laptop'")
    a = ap.parse_args(argv)
    scopes = [f"slurm:{x.strip().removeprefix('slurm:')}" for x in a.scopes.split(",") if x.strip()]
    bad = [x for x in scopes if x not in ("slurm:read", "slurm:write", "slurm:admin")]
    if bad:
        raise SystemExit(f"unknown scope(s): {bad}")
    tok = secrets.token_urlsafe(32)
    entry = {"name": a.name, "sha256": hashlib.sha256(tok.encode()).hexdigest(), "slurm_user": a.user,
             "scopes": scopes}
    print(f"Token for the client (shown once; keep it secret):\n  {tok}\n")
    print(f"Add this entry to the server's tokens.json list:\n  {json.dumps(entry)}")


def main() -> None:
    import sys

    if sys.argv[1:2] == ["token"]:
        return token_main(sys.argv[2:])
    ap = argparse.ArgumentParser(prog="slurm-rest-mcp", description="MCP server for Slurm via slurmrestd")
    ap.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    cfg = Config.from_env()
    mcp = create_server(cfg)
    if not args.http:
        mcp.run()  # stdio
        return
    check_http_exposure(cfg, args.host)
    import uvicorn

    app = build_http_app(mcp, cfg)
    # proxy_headers: honour X-Forwarded-* only from the proxies in MCP_FORWARDED_ALLOW_IPS
    # (a TLS-terminating ingress or tunnel in front of us).
    uvicorn.run(app, host=args.host, port=args.port, proxy_headers=True,
                forwarded_allow_ips=cfg.forwarded_allow_ips,
                log_level=args.log_level.lower())


if __name__ == "__main__":
    main()
