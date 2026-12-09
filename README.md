# slurm-rest-mcp

An [MCP](https://modelcontextprotocol.io) server that lets AI assistants (Claude Desktop, Claude Code,
any MCP client) inspect, and optionally use, a Slurm cluster through **slurmrestd**, Slurm's REST API. It is written for
both users ("why is my job pending?", "how efficient was job 1234?") and admins ("which nodes are
drained and why?", "what limits does this QOS set?").

- **Read-only by default.** Read tools can only send GET requests. Submitting and cancelling jobs are two
  separate opt-in tools (`MCP_ENABLE_WRITE=1` plus the `slurm:write` scope), and each one asks a human
  to confirm first.
- **Short answers.** slurmrestd's job object has about 140 fields. Tools return the 10–20 that matter, in the
  units `squeue`/`sacct`/`seff` use, and every list is paged.
- **Acts as the caller.** Each MCP caller maps to a Slurm user. The server mints a short-lived Slurm JWT
  for that user, so Slurm's own authorization (`PrivateData`, associations, admin levels) still applies.
- **Site-aware.** Optional site profiles add local policy on top of generic Slurm, e.g. `nersc`.

Tested against Slurm 26.05 (REST API `v0.0.45`) on a [Slinky](https://github.com/SlinkyProject)
cluster. `v0.0.44` is detected but untested.

**Documentation:** [Setup](docs/setup.md) (local, shared HTTP, Kubernetes; clients; troubleshooting) ·
[User guide](docs/user-guide.md) (what to ask, submitting and cancelling) ·
[Examples](examples/) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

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
| `slurm_job_submit` | `sbatch` | **Opt-in write:** submit a batch script as the caller, after confirmation |
| `slurm_job_cancel` | `scancel` | **Opt-in write:** cancel a job as the caller, after confirmation (annotated destructive) |

Read tools are annotated `readOnlyHint`. With inbound auth, `tools/list` is filtered per caller: admin
tools need the `slurm:admin` scope, write tools need `slurm:write`.

### Submitting and cancelling: how confirmation works

Nothing changes on the cluster until a human says yes. The preview shows the whole script (and its
SHA-256), not just a summary, so what is approved is what runs:

1. **Elicitation** (preferred). If the client supports it, the server asks the human directly with a
   readable summary ("Submit this Slurm job? qos: debug, time_limit: 00:02:00, ...") and acts only on
   an explicit accept.
   - On 2026-07-28 connections this is a multi-round-trip `input_required` result, and the answer is
     bound to the exact request through sealed `request_state`.
   - On 2025-11-25 connections (for example via `mcp-remote`) it is a server-to-client request. That
     needs `MCP_STATEFUL=1`, because a stateless server cannot route the answer back.
2. **Confirmation token** (fallback). The first call returns a preview and a 5-minute, single-use HMAC
   token bound to (Slurm user, action, exact payload); only a second call carrying the token acts, once.
   A changed script, job or user invalidates it. This is a deliberate two-step that relies on the model showing the
   preview and on the client's own tool-approval prompt. It is not proof that a human approved.

Slurm still has the last word: a user cannot cancel someone else's job unless they are a Slurm
operator or admin.

`slurm_job_submit` parses `#SBATCH` lines itself, because **slurmrestd ignores them** (see quirks below).
It supports the common options (`--job-name --account --partition --qos --constraint --nodes --ntasks
--ntasks-per-node --cpus-per-task --time --mem --mem-per-cpu --gpus* --gres --array --output --error
--dependency --reservation --comment --chdir --[no-]requeue`). Any other option is rejected rather than
silently dropped. The job then gets the same partition, feature and site-policy checks as
`slurm_batch_script_draft`.

## Quick start (local, stdio)

```sh
# A token from the cluster (any login node):  scontrol token lifespan=3600  ->  SLURM_JWT=...
export SLURM_REST_URL=http://slurmrestd.example.org:6820
export SLURM_JWT=eyJ...          # or SLURM_JWT_CMD="ssh login scontrol token" to refresh automatically
uvx --from git+https://github.com/sevaepsteyn/slurm-rest-mcp slurm-rest-mcp     # stdio server
```

## Running as a shared HTTP service

```sh
slurm-rest-mcp token --user alice --scopes read,write --name alice-laptop   # per-user client token
slurm-rest-mcp --http --host 0.0.0.0 --port 8000      # Streamable HTTP at /mcp, health at /healthz
```

The full walkthrough, including TLS and the JWT key, is in [docs/setup.md](docs/setup.md).

For a Kubernetes deployment next to slurmrestd, see [deploy/k8s/slurm-rest-mcp.example.yaml](deploy/k8s/slurm-rest-mcp.example.yaml) (copy it to `slurm-rest-mcp.yaml`, which is git-ignored, and set your host names)
(non-root, read-only root filesystem, no service-account token, probes).

| Variable | Meaning |
|---|---|
| `SLURM_REST_URL` | slurmrestd base URL (required) |
| `SLURM_JWT_KEY_FILE` | slurmctld's `jwt_key` (HS256). Enables per-caller tokens. **Privileged** (see below) |
| `SLURM_JWT` / `SLURM_JWT_CMD` / `SLURM_USER` | Single-identity alternative for local use |
| `MCP_AUTH` | `none` (stdio/dev), `tokens` (hashed API tokens) or `oidc` |
| `MCP_TOKENS_FILE` | JSON list: `{"name","sha256","slurm_user","scopes":["slurm:read","slurm:write","slurm:admin"]}` |
| `MCP_OIDC_ISSUER`, `MCP_OIDC_JWKS_URI`, `MCP_OIDC_AUDIENCE`, `MCP_OIDC_USER_CLAIM`, `MCP_BASE_URL` | OIDC resource-server mode; publishes RFC 9728 metadata (**untested**) |
| `MCP_ALLOWED_HOSTS` | Host names clients use besides localhost. Host/Origin checking (DNS-rebinding protection) is always on |
| `MCP_DENIED_USERS` | Slurm users the server never acts as (default `root,slurm`) |
| `MCP_FORWARDED_ALLOW_IPS` | Proxies trusted for `X-Forwarded-*` (default `127.0.0.1`) |
| `MCP_INSECURE_NO_AUTH` | `1` allows `MCP_AUTH=none` over HTTP on a non-loopback address. Avoid |
| `MCP_LOCAL_ADMIN` | `1` exposes admin tools when `MCP_AUTH=none` |
| `MCP_ENABLE_WRITE` | `1` registers `slurm_job_submit` / `slurm_job_cancel` (default off) |
| `MCP_STATEFUL` | `1` keeps sessions in memory (one replica). Needed for elicitation with 2025-11-25 clients |
| `SLURM_MCP_SITE` | `generic` (default) or `nersc` |

`slurm-rest-mcp token` prints a new token for the client and the tokens-file entry, which stores only
its SHA-256.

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
  slurm.conf every user can see every job.
- **Users must exist where Slurm runs.** A user name slurmctld cannot resolve silently becomes `nobody`,
  not an error. slurmrestd also needs the users, or job owners come back as `""`.
- **Read-only unless enabled, enforced in code.** Read tools and the admin passthrough only issue GET;
  the passthrough accepts only versioned `/slurm|slurmdb|util/v0.0.x/` paths. The only non-GET calls are
  `submit_job` and `cancel_job`, which refuse to run unless `MCP_ENABLE_WRITE=1`. A write is never
  retried automatically.
- **Untrusted text.** Job names, comments and node reasons are user-controlled. The server instructions
  tell the model to treat them as data, not instructions.
- **No privileged or unauthenticated defaults.** Over HTTP the server refuses `MCP_AUTH=none` on a
  non-loopback address, never acts as `root`/`slurm`, and rejects requests without a token when auth
  is on. IDs that become URL path segments are validated.
- **Audit.** Every tool call is logged as JSON with tool, Slurm user, client and arguments;
  submissions also record the script's SHA-256.

See [SECURITY.md](SECURITY.md) for the full list of controls and how to report a vulnerability.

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
- `POST /slurm/v0.0.45/job/submit` **ignores `#SBATCH` directives** in the script; the job runs with
  partition defaults. Options must go in the `job` object, so the server parses directives itself.
- `DELETE /slurm/v0.0.45/job/{id}` reports a refusal (e.g. another user's job) as HTTP 200 with an
  empty `errors` list; the real result is in `status[].error`. The server checks it.

## License

BSD 3-Clause, see [LICENSE](LICENSE).

## Development

```sh
uv sync && uv run pytest        # offline tests replay responses recorded from a 26.05 cluster
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap

1. More write tools: hold/release and job updates for users; drain/resume for admins.
2. A NERSC Superfacility API backend (asynchronous tasks, 10-minute OAuth tokens) behind the same tools.
3. Public deployment recipe: OIDC, Cloudflare Tunnel or Tailscale Funnel, and the Claude connector flow.
4. Evaluations from realistic user/admin tasks, measuring tokens, call counts and errors.
