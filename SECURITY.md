# Security

## Reporting a vulnerability

Please report security issues privately through GitHub's
[private vulnerability reporting](https://github.com/sevaepsteyn/slurm-rest-mcp/security/advisories/new),
not in public issues. Expect an acknowledgement within a week. Include the version, your configuration
(`MCP_AUTH`, writes enabled or not) and steps to reproduce.

## What this server can do, and what protects it

This server holds slurmctld's **JWT signing key** in multi-user mode. That key can act as any Slurm
user, so a compromise of the server is a compromise of every Slurm account. Run it like Slurm
infrastructure. Defences in the code:

| Risk | Control |
|---|---|
| Unauthenticated access | Refuses `MCP_AUTH=none` over HTTP on non-loopback addresses (override: `MCP_INSECURE_NO_AUTH=1`) |
| DNS rebinding from a browser | Host/Origin checking always on; only localhost and `MCP_ALLOWED_HOSTS` accepted |
| Acting as privileged users | Never mints tokens for `root`/`slurm` (`MCP_DENIED_USERS`) or invalid names; no root fallback |
| Callers picking their identity | Tokens mode: identity comes from the server's tokens file. OIDC: only the configured claim |
| Missing token on an authenticated server | Rejected, never mapped to a default user |
| Reaching endpoints beyond a tool's purpose | IDs validated (`\d+(_\d+)?`, node-name charset); no dot segments or escapes in paths; raw API GET is admin-scoped |
| Unintended writes | Writes off by default; `slurm:write` scope; human confirmation per action |
| Hidden payloads in approved jobs | The preview and confirmation question show the full script and its SHA-256 |
| Replaying an approval | Confirmation tokens are HMAC-bound to user, action and exact payload, expire in 5 minutes, and are single-use |
| Prompt injection via job names, comments, node reasons | Server instructions mark them as data; writes still need human confirmation |
| Leaking internals in errors | Unexpected exceptions are masked (`mask_error_details`); slurmrestd's address is logged, not returned |
| Log forging | Audit lines are JSON-encoded; submissions record the script's SHA-256 |
| Spoofed client addresses | `X-Forwarded-*` trusted only from `MCP_FORWARDED_ALLOW_IPS` |

## Known limitations

- Confirmation tokens and sessions are per process: run **one replica**.
- No per-caller rate limiting yet. Every read tool calls slurmrestd, which loads slurmctld; put a
  rate limit in your proxy if you expose the server widely.
- The token-based confirmation fallback forces a visible preview step but cannot prove a human
  approved. Clients that support MCP elicitation ask the human directly.
- OIDC mode is implemented but not yet tested against a real identity provider.
- Static tokens are compared as SHA-256 hashes; revoke by deleting the entry and restarting.
- The Dockerfile's base images are referenced by tag; pin them by digest for production builds.
