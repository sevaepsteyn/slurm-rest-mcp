# slurm-rest-mcp

An [MCP](https://modelcontextprotocol.io) server that lets AI assistants (Claude Desktop, Claude Code,
any MCP client) inspect a Slurm cluster through **slurmrestd**, Slurm's REST API. It is written for
both users ("why is my job pending?", "how efficient was job 1234?") and admins ("which nodes are
drained and why?", "what limits does this QOS set?").

- **Read-only.** The HTTP client can only send GET requests; write tools will come later as separate,
  confirmed tools (see Roadmap).
- **Short answers.** slurmrestd's job object has about 140 fields. Tools return the 10–20 that matter, in the
  units `squeue`/`sacct`/`seff` use, and every list is paged.
- **Acts as the caller.** Each MCP caller maps to a Slurm user. The server mints a short-lived Slurm JWT
  for that user, so Slurm's own authorization (`PrivateData`, associations, admin levels) still applies.
- **Site-aware.** Optional site profiles add local policy on top of generic Slurm, e.g. `nersc`.

Tested against Slurm 26.05 (REST API `v0.0.45`) on a [Slinky](https://github.com/SlinkyProject)
cluster. `v0.0.44` is detected but untested.

## Tools

| Tool | Like | Purpose |
|---|---|---|
| `slurm_cluster_status` | `sdiag`, `sinfo -s` | Health, version, node/job counts, scheduler load, who you are |
| `slurm_jobs_search` | `squeue` | Live queue with filters (user, state, partition, account, name) |
| `slurm_job_get` | `scontrol show job`, `sacct`, `seff` | One job: pending-reason explanation, expected start, steps, efficiency |
| `slurm_jobs_history` | `sacct` | Finished jobs in a time window (`now-7days`, ISO or unix time) |
| `slurm_nodes_search` / `slurm_node_get` | `sinfo -N`, `scontrol show node` | Usable CPUs/memory, drain reasons, jobs on a node |
| `slurm_partitions_list` | `scontrol show partition` | Limits, QOS/account restrictions, live node states |
| `slurm_reservations_list` | `scontrol show res` | Maintenance windows and other reservations |
| `slurm_fairshare_get` | `sshare` | Shares, usage, fair-share factor |
| `slurm_limits_get` | `sacctmgr show assoc/qos` | Association and QOS limits that are actually set |
| `slurm_config_get` | `scontrol show config` | slurm.conf parameters (filter by name or value) |
| `slurm_batch_script_draft` | – | Writes an sbatch script, checks it against the live cluster and site policy. Never submits |
| `slurm_api_search` / `slurm_api_get` | – | **Admin scope only:** search the OpenAPI spec and make raw GET requests for anything else |

All tools are annotated `readOnlyHint`. With inbound auth, the admin tools appear in `tools/list` only for
tokens with the `slurm:admin` scope.

## Quick start (local, stdio)

```sh
# A token from the cluster (any login node):  scontrol token lifespan=3600  ->  SLURM_JWT=...
export SLURM_REST_URL=http://slurmrestd.example.org:6820
export SLURM_JWT=eyJ...          # or SLURM_JWT_CMD="ssh login scontrol token" to refresh automatically
uvx --from git+https://github.com/<owner>/slurm-rest-mcp slurm-rest-mcp     # stdio server
```

## Running as a shared HTTP service

```sh
slurm-rest-mcp --http --host 0.0.0.0 --port 8000      # Streamable HTTP at /mcp, health at /healthz
```

For a Kubernetes deployment next to slurmrestd, see [deploy/k8s/slurm-rest-mcp.yaml](deploy/k8s/slurm-rest-mcp.yaml)
(non-root, read-only root filesystem, no service-account token, probes).

| Variable | Meaning |
|---|---|
| `SLURM_REST_URL` | slurmrestd base URL (required) |
| `SLURM_JWT_KEY_FILE` | slurmctld's `jwt_key` (HS256). Enables per-caller tokens. **Privileged** (see below) |
| `SLURM_JWT` / `SLURM_JWT_CMD` / `SLURM_USER` | Single-identity alternative for local use |
| `MCP_AUTH` | `none` (stdio/dev), `tokens` (hashed API tokens) or `oidc` |
| `MCP_TOKENS_FILE` | JSON list: `{"name","sha256","slurm_user","scopes":["slurm:read","slurm:admin"]}` |
| `MCP_OIDC_ISSUER`, `MCP_OIDC_JWKS_URI`, `MCP_OIDC_AUDIENCE`, `MCP_OIDC_USER_CLAIM`, `MCP_BASE_URL` | OIDC resource-server mode; publishes RFC 9728 metadata (**untested**) |
| `MCP_ALLOWED_HOSTS` | Host names clients use. Turns on strict Host/Origin checking (DNS-rebinding protection) |
| `MCP_LOCAL_ADMIN` | `1` exposes admin tools when `MCP_AUTH=none` |
| `SLURM_MCP_SITE` | `generic` (default) or `nersc` |

Create a token entry: `python -c "import secrets;print(secrets.token_urlsafe(32))"` gives the token for
the client; store only `sha256` of it on the server.

### Connecting clients

- **Claude Code:** `claude mcp add --transport http slurm https://mcp.example.org/mcp --header "Authorization: Bearer <token>"`
- **Claude Desktop, server on a private network:** Desktop's *custom connectors* are called from
  Anthropic's cloud and need a public HTTPS URL. For a LAN/VPN server, use a local stdio bridge such as
  [`mcp-remote`](https://github.com/geelen/mcp-remote):
  `npx -y mcp-remote http://10.0.0.5:8000/mcp --allow-http --transport http-only --header "Authorization:Bearer ${TOKEN}"`
- **Claude Desktop / claude.ai connector:** put the server behind public HTTPS (Cloudflare Tunnel,
  Tailscale Funnel, an ingress) and use `MCP_AUTH=oidc`.

## Security model

- **Who you are, to Slurm.** The server authenticates the MCP client, maps it to a Slurm user, and
  calls slurmrestd with a 5-minute JWT minted for that user (claim `sun`). Client tokens are never
  forwarded to slurmrestd.
- **The JWT key is a skeleton key.** Anyone holding `SLURM_JWT_KEY_FILE` can act as any Slurm user,
  including root/SlurmUser. Run the server like other Slurm infrastructure, keep the key in a Secret
  mounted read-only, and keep `slurm:admin` tokens rare.
- **Visibility is Slurm's job.** Slurm decides what each user can see. Without `PrivateData` in
  slurm.conf every user can see every job. Also, a user name slurmctld cannot resolve becomes
  `nobody`, not an error.
- **Read-only, enforced in code.** `SlurmClient` has no method that issues anything but GET. The admin
  passthrough accepts only versioned `/slurm|slurmdb|util/v0.0.x/` paths.
- **Untrusted text.** Job names, comments and node reasons are user-controlled. The server instructions
  tell the model to treat them as data, not instructions.
- **Audit.** Every tool call is logged with tool, Slurm user, client and arguments.

## Site profiles

`SLURM_MCP_SITE=nersc` adds Perlmutter policy from docs.nersc.gov (retrieved 2026-12-08) to the
server instructions and to `slurm_batch_script_draft`:

- `-C cpu|gpu|gpu&hbm40g|gpu&hbm80g` is required.
- `-A <project>` should be set.
- QOS limits apply (debug is the default; interactive QOS is salloc-only; preempt has a 2-hour minimum).
- The documented `-c` rule applies: 2 × floor(cores/tasks per node).
- GPU jobs must request GPUs explicitly.

Policies change: verify them against [NERSC's docs](https://docs.nersc.gov/jobs/policy/).
NERSC users do not reach slurmrestd directly. Programs go through the
[Superfacility API](https://docs.nersc.gov/services/sfapi/), hence the SFAPI backend on the roadmap.

## Design notes

The design follows published MCP guidance: Anthropic's
[Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents)
and [code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp),
Cloudflare's [Code Mode](https://blog.cloudflare.com/code-mode-mcp/), Google's
[MCP server optimization standards](https://developers.google.com/connected-apps/mcp/server-optimization),
and the MCP specification.

- **Tools follow tasks, not endpoints.** slurmrestd has about 60 GET endpoints. Twelve curated tools cover
  common questions, and a scoped generic GET plus spec search (a small "code mode") covers the rest for admins.
- **Small, predictable output.** Results are curated fields, `response_format=concise|detailed`, paged
  lists with `next_offset` and a hint on how to narrow, and the units Slurm users already know.
- **Errors you can act on.** Errors say what to try next, for example "not in the queue or accounting; widen
  `start` in slurm_jobs_history".
- **Annotations are hints; enforcement happens in the server.** That is why the client is GET-only and
  scopes filter `tools/list`.

### slurmrestd 26.05 quirks worked around

- `/slurmdb/v0.0.45/jobs/?state=...` matches nothing for valid states, and returns HTTP 500
  "Unknown flag" for short codes (`CD`). The server filters by state itself.
- ISO-8601 `start_time` values crash the slurmdb endpoint (HTTP 500, non-JSON body). The server
  converts them to unix seconds.
- An unknown job is a 404 from slurmctld but a 200 with an empty list from slurmdbd. An unknown node is
  a generic "Failure to query node" error.

## License

BSD 3-Clause, see [LICENSE](LICENSE).

## Development

```sh
uv sync && uv run pytest        # offline tests replay responses recorded from a 26.05 cluster
```

## Roadmap

1. Write tools behind a `slurm:write` scope with human confirmation (MCP elicitation): submit from a
   drafted script, cancel, hold/release; admin drain/resume.
2. A NERSC Superfacility API backend (asynchronous tasks, 10-minute OAuth tokens) behind the same tools.
3. Public deployment recipe: OIDC, Cloudflare Tunnel or Tailscale Funnel, and the Claude connector flow.
4. Evaluations from realistic user/admin tasks, measuring tokens, call counts and errors.
