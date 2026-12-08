"""CLI: `slurm-rest-mcp` (stdio, for local clients) or `slurm-rest-mcp --http` (Streamable HTTP)."""

from __future__ import annotations

import argparse
import logging

from .config import Config
from .server import create_server


def build_http_app(mcp, cfg: Config):
    """Streamable HTTP app. With MCP_ALLOWED_HOSTS set, Host/Origin checking is strict (DNS-rebinding
    protection); FastMCP leaves it off by default, and allowed_hosts alone does not enable it."""
    stateless = not cfg.stateful
    if cfg.allowed_hosts:
        return mcp.http_app(path="/mcp", stateless_http=stateless, host_origin_protection=True,
                            allowed_hosts=cfg.allowed_hosts)
    return mcp.http_app(path="/mcp", stateless_http=stateless)


def main() -> None:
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
    import uvicorn

    app = build_http_app(mcp, cfg)
    # proxy_headers: honour X-Forwarded-* from a TLS-terminating ingress/tunnel in front of us.
    uvicorn.run(app, host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="*",
                log_level=args.log_level.lower())


if __name__ == "__main__":
    main()
