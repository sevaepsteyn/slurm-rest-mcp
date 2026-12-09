# Setup

This guide takes you from a Slurm cluster with slurmrestd to an AI assistant that can answer
questions about it. Pick the deployment that fits:

| Mode | Who uses it | Inbound auth | Acts as |
|---|---|---|---|
| [A. Local (stdio)](#a-local-stdio) | One person, on their own machine | none (no network listener) | You, with your own Slurm token |
| [B. Shared HTTP service](#b-shared-http-service) | A team, a lab, a center | per-user tokens or OIDC | Each caller's own Slurm user |
| [C. Kubernetes (Slinky)](#c-kubernetes-next-to-slinky) | Clusters run on Kubernetes | per-user tokens or OIDC | Each caller's own Slurm user |

All modes need [prerequisites](#prerequisites) on the Slurm side first. Then
[connect a client](#connect-a-client) and [check it works](#check-it-works).

## Prerequisites

### On the cluster

1. **slurmrestd is running** and reachable from wherever this server runs. Check from that machine:
   ```sh
   curl -s http://slurmrestd.example.org:6820/openapi/v3 | head -c 200
   ```
   The server supports REST API `v0.0.45` (Slurm 25.11/26.05) and detects `v0.0.44`.
2. **JWT authentication is enabled** in slurm.conf and slurmdbd.conf:
   ```
   AuthAltTypes=auth/jwt
   AuthAltParameters=jwt_key=/etc/slurm/jwt_hs256.key
   ```
   and slurmrestd is started with `-a rest_auth/jwt` (or the equivalent unit/env setting).
3. **Accounting (slurmdbd)** is configured, if you want job history, fair-share and limits.
   Without it the live-queue tools still work.
4. **Users exist everywhere Slurm resolves names.** slurmctld maps a user name to a uid; an unknown
   name silently becomes `nobody`. slurmrestd also resolves uids back to names, so it needs the same
   passwd entries (via LDAP/SSSD or local files). If job owners show up as `""`, this is why.
5. Optional but recommended: `PrivateData=jobs,usage,users` in slurm.conf if users should not see
   each other's jobs. Slurm, not this server, decides what each user can see.

### On the machine running the server

- Python 3.12+ and [uv](https://docs.astral.sh/uv/) (or pip), **or** Docker.
- Network access to slurmrestd.

Install options:

```sh
uvx --from git+https://github.com/sevaepsteyn/slurm-rest-mcp slurm-rest-mcp --help   # run without installing
pip install git+https://github.com/sevaepsteyn/slurm-rest-mcp                         # or install
docker build -t slurm-rest-mcp .                                                       # or a container
```

## A. Local (stdio)

The MCP client (Claude Desktop, Claude Code, ...) starts the server as a subprocess. Nothing listens
on the network, so no inbound auth is needed: the server acts as one Slurm user, you.

1. Get a Slurm token. On a login node:
   ```sh
   scontrol token lifespan=86400       # prints SLURM_JWT=eyJ...
   ```
   Tokens expire. To refresh automatically, give the server a command instead of a token:
   `SLURM_JWT_CMD="ssh login.example.org scontrol token lifespan=3600"` (needs key-based ssh).
2. Configure your client with the environment from
   [examples/server/local-stdio.env](../examples/server/local-stdio.env). For Claude Desktop, see
   [examples/clients/claude_desktop_config.stdio.json](../examples/clients/claude_desktop_config.stdio.json).
   For Claude Code:
   ```sh
   claude mcp add slurm \
     --env SLURM_REST_URL=https://slurmrestd.example.org:6820 \
     --env SLURM_JWT_CMD="ssh login.example.org scontrol token lifespan=3600" \
     --env SLURM_USER=alice \
     -- uvx --from git+https://github.com/sevaepsteyn/slurm-rest-mcp slurm-rest-mcp
   ```
3. Optional: `MCP_ENABLE_WRITE=1` adds submit and cancel (each asks you first);
   `MCP_LOCAL_ADMIN=1` adds the raw-API admin tools.

The server refuses to run as `root` (or the Slurm service user): use your own account.

## B. Shared HTTP service

One server, many people. Each person gets a token that maps to their Slurm user; the server mints a
5-minute Slurm JWT for that user on every request, so Slurm's own permissions apply to each of them.

### 1. Give the server the cluster's JWT key

Copy slurmctld's `jwt_key` to the server host, readable only by the service account:

```sh
install -o slurm-mcp -m 0400 /etc/slurm/jwt_hs256.key /etc/slurm-rest-mcp/jwt.key
```

> **This key can impersonate any Slurm user.** Treat the server like Slurm infrastructure:
> a dedicated account, no shell access for others, key never in git or images. If you cannot
> accept that, use mode A per user instead.

### 2. Create tokens

For each person (or service), on any machine with the package installed:

```sh
slurm-rest-mcp token --user alice --scopes read,write --name alice-laptop
```

It prints the token once (give it to Alice over a secure channel) and a JSON entry with only its
SHA-256. Collect the entries into a list in `/etc/slurm-rest-mcp/tokens.json`
([example](../examples/server/tokens.example.json)), mode 0400.

Scopes:

| Scope | Grants |
|---|---|
| `slurm:read` | All read tools (what Slurm lets that user see) |
| `slurm:write` | `slurm_job_submit`, `slurm_job_cancel`, if the server has `MCP_ENABLE_WRITE=1` |
| `slurm:admin` | `slurm_api_search`, `slurm_api_get` (raw GET of any slurmrestd endpoint) |

Scopes control which *tools* a caller gets; the Slurm user controls what those tools may *do*.
`slurm:admin` with an ordinary user is still limited by Slurm. The server never acts as `root` or
`slurm` (`MCP_DENIED_USERS`); give admins a named account with a Slurm `AdminLevel`
(`AdminLevel=Operator` lets them manage other users' jobs; draining and resuming nodes needs
`AdminLevel=Admin`).

To revoke a token, delete its entry and restart the server.

### 3. Run it

Use [examples/server/http-tokens.env](../examples/server/http-tokens.env) as the starting point:

```sh
set -a; . /etc/slurm-rest-mcp/env; set +a
slurm-rest-mcp --http --host 0.0.0.0 --port 8000
```

- Streamable HTTP endpoint: `http://<host>:8000/mcp`; health check: `/healthz`.
- `MCP_ALLOWED_HOSTS` must list every host name clients use in the URL (localhost is always allowed).
  Requests with any other `Host` get HTTP 421: this blocks DNS-rebinding attacks.
- The server refuses `MCP_AUTH=none` on a non-loopback address.

### 4. Put TLS in front

Tokens and job scripts must not cross a network in cleartext. Terminate TLS in a reverse proxy
(nginx, Caddy, an ingress, Cloudflare Tunnel, Tailscale) and set `MCP_FORWARDED_ALLOW_IPS` to the
proxy's address so the server trusts its `X-Forwarded-*` headers. Disable response buffering for
`/mcp` (MCP streams responses). A private network or VPN is a reasonable substitute for a lab; the
client then needs `--allow-http` (see below).

### OIDC instead of static tokens

For a center with an identity provider, set `MCP_AUTH=oidc` with `MCP_OIDC_ISSUER`,
`MCP_OIDC_JWKS_URI`, `MCP_OIDC_AUDIENCE`, `MCP_BASE_URL`, and `MCP_OIDC_USER_CLAIM`: the claim that
holds the Slurm user name. Use a claim **users cannot change themselves** (for example a uid from
LDAP), not a display name or an editable username. The server publishes OAuth protected-resource
metadata (RFC 9728) so clients can discover the IdP. This mode is implemented but not yet tested
against a real IdP.

## C. Kubernetes, next to Slinky

[Slinky](https://github.com/SlinkyProject) runs Slurm on Kubernetes; its chart creates a
`slurm-restapi` Service and the JWT key Secret `slurm-auth-jwt`.

1. Build the image and push it where your cluster can pull it (or `kind load docker-image`):
   ```sh
   docker build -t registry.example.org/slurm-rest-mcp:0.2.0 .
   ```
2. Create the tokens Secret:
   ```sh
   kubectl -n slurm create secret generic slurm-rest-mcp-tokens --from-file=tokens.json
   ```
3. Copy [deploy/k8s/slurm-rest-mcp.example.yaml](../deploy/k8s/slurm-rest-mcp.example.yaml) to
   `deploy/k8s/slurm-rest-mcp.yaml` (git-ignored), then set the image, `MCP_ALLOWED_HOSTS`,
   `MCP_BASE_URL`, the Ingress host and TLS secret, and the NetworkPolicy's ingress namespace.
   ```sh
   kubectl apply -f deploy/k8s/slurm-rest-mcp.yaml
   kubectl -n slurm rollout status deploy/slurm-rest-mcp
   ```
4. Make sure the Slurm pods know your users (requirement 4 above): slurmctld *and* slurmrestd need
   their passwd entries, the worker and login pods need real accounts and home directories.

The manifest runs one replica (confirmation tokens and in-memory sessions are per process), as a
non-root user with a read-only root filesystem, no Kubernetes API token, and probes on `/healthz`.

**Single-host lab without an ingress:** change the Service to `type: NodePort`, list the host's
LAN address and name in `MCP_ALLOWED_HOSTS`, and reach it over a VPN. Don't expose that to the internet.

## Connect a client

| Client | Server is local (A) | Server is on a private network | Server has public HTTPS |
|---|---|---|---|
| Claude Code | `claude mcp add slurm -- uvx ...` (above) | `claude mcp add --transport http slurm http://host:8000/mcp --header "Authorization: Bearer $TOKEN"` | same, with `https://` |
| Claude Desktop | [stdio config](../examples/clients/claude_desktop_config.stdio.json) | [bridge config](../examples/clients/claude_desktop_config.remote.json) + [mcp-remote-bridge.sh](../examples/clients/mcp-remote-bridge.sh) | Settings → Connectors → Add custom connector (with OIDC) |
| Other MCP clients | stdio command | Streamable HTTP + `Authorization: Bearer` | same |

Why the bridge: Claude Desktop's custom connectors are called from Anthropic's cloud, which cannot
reach a private address. [`mcp-remote`](https://github.com/geelen/mcp-remote) runs on your machine,
speaks stdio to Desktop and HTTP to the server. It needs Node.js. Keep the token in a file
(mode 600) that the script reads, not in the JSON config.

After editing `claude_desktop_config.json`, quit and restart Claude Desktop.

## Check it works

Ask the assistant: **"What's the status of the cluster, and who am I to Slurm?"** It should call
`slurm_cluster_status` and report the Slurm version, node counts and your Slurm user.

From a shell, without an AI client:

```sh
curl -s http://host:8000/healthz                       # {"ok":true,"time":...}
npx @modelcontextprotocol/inspector                     # interactive tool browser; Streamable HTTP, add the header
```

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `HTTP 421 Misdirected Request` | The Host in the client URL isn't in `MCP_ALLOWED_HOSTS`. Add it (IP or name, `*.example.org` patterns work). |
| `401` / client says unauthorized | Wrong token, or its hash isn't in tokens.json. Regenerate with `slurm-rest-mcp token`. |
| Tools list lacks submit/cancel | Server lacks `MCP_ENABLE_WRITE=1`, or the token lacks `slurm:write`. |
| "Refusing to serve MCP_AUTH=none on 0.0.0.0" | Set `MCP_AUTH=tokens` (or bind to 127.0.0.1). |
| "Refusing to act as Slurm user 'root'" | Set `SLURM_USER` to a real user; don't run as root. |
| `Cannot reach slurmrestd` | Wrong `SLURM_REST_URL`, network policy, or slurmrestd down. `curl $SLURM_REST_URL/openapi/v3`. |
| `Authentication failure` / 401 from slurmrestd | Wrong JWT key, or an expired `SLURM_JWT`. Compare the key with slurm.conf's `jwt_key`. |
| Jobs owned by `""` or run as `nobody` | The user is unknown to slurmrestd or slurmctld; see prerequisite 4. |
| Submit returns a preview but never asks you | The client doesn't support elicitation. Approve in chat; the assistant resends with the token. With mcp-remote, set `MCP_STATEFUL=1` so the server can ask. |
| "confirm_token was already used" | Each approval works once. Ask again for a fresh preview. |
| Claude Desktop doesn't show the server | Check `~/Library/Logs/Claude/mcp-server-slurm.log`; restart Desktop after config changes. |
