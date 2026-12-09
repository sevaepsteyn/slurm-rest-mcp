# Examples

| Path | What it is |
|---|---|
| [server/local-stdio.env](server/local-stdio.env) | Environment for running the server on your laptop as one Slurm user |
| [server/http-tokens.env](server/http-tokens.env) | Environment for a shared HTTP server with per-user tokens |
| [server/tokens.example.json](server/tokens.example.json) | Shape of `MCP_TOKENS_FILE` (hashes only, never raw tokens) |
| [clients/claude_desktop_config.stdio.json](clients/claude_desktop_config.stdio.json) | Claude Desktop runs the server locally (stdio) |
| [clients/claude_desktop_config.remote.json](clients/claude_desktop_config.remote.json) | Claude Desktop connects to a shared server on a private network via a bridge |
| [clients/mcp-remote-bridge.sh](clients/mcp-remote-bridge.sh) | The bridge script that config calls; reads the token from a file |
| [jobs/](jobs/) | Batch scripts that `slurm_job_submit` accepts as-is |

The deployment manifest lives in [../deploy/k8s/slurm-rest-mcp.example.yaml](../deploy/k8s/slurm-rest-mcp.example.yaml).
Step-by-step instructions are in [../docs/setup.md](../docs/setup.md).
