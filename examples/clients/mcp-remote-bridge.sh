#!/bin/sh
# Claude Desktop -> (stdio) mcp-remote -> (HTTP) slurm-rest-mcp on a private network / VPN.
# Desktop's built-in custom connectors are called from Anthropic's cloud, so they cannot reach a
# private address; this bridge runs on your machine instead. Needs Node.js (npx).
#
# Install: copy to ~/.config/slurm-rest-mcp/, chmod 700, put your token (from your admin, created
# with `slurm-rest-mcp token`) in ~/.config/slurm-rest-mcp/token with mode 600.
set -eu
URL="${SLURM_MCP_URL:-http://mcp.example.internal:8000/mcp}"
TOKEN="$(cat "${SLURM_MCP_TOKEN_FILE:-$HOME/.config/slurm-rest-mcp/token}")"
# --allow-http only because the link is private (VPN/LAN). Use https:// whenever you can.
exec npx -y mcp-remote "$URL" --allow-http --transport http-only \
  --header "Authorization:Bearer ${TOKEN}"
