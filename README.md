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

## Example conversations

These were recorded with Claude Code against the
lab cluster this project is developed on: Slurm 26.05 on [Slinky](https://github.com/SlinkyProject),
two nodes, and Perlmutter-style QOSes. Ordinary users are `alice` and `bob`; `seva` is a Slurm Administrator. Every
tool call and result is real. Long replies are trimmed (…), and a few lists and tables are condensed;
italics summarize.

<details open>
<summary><b>User: submit a job, then check how it went</b></summary>

> **alice:** Can you submit this for me?
> ```bash
> #!/bin/bash
> #SBATCH --job-name=hello
> #SBATCH --qos=debug
> #SBATCH --time=00:02:00
> #SBATCH --ntasks=2
> #SBATCH --mem=500M
> #SBATCH --output=hello-%j.out
> srun hostname
> sleep 20
> echo done
> ```

`slurm_job_submit(script=…)` → `needs_confirmation`: a preview with the parsed `#SBATCH` options and the full script

> **Claude:** The job is ready but hasn't been submitted yet. The cluster asks for your OK before it goes in.
> It would run like this:
>
> | | |
> |---|---|
> | Slurm user | `alice` |
> | Job name | `hello` |
> | QOS | `debug` |
> | Nodes / tasks | 1 / 2 |
> | Time limit | 00:02:00 |
> | Memory | 500M per node |
> | Output | `/home/alice/hello-<jobid>.out` |
>
> The script is exactly what you pasted. Should I submit it?

> **alice:** Yes, go ahead.

`slurm_job_submit(script=…, confirm_token=…)` → `{"status": "submitted", "job_id": "54"}`

> **Claude:** I submitted it as job **54**. Its output will go to `/home/alice/hello-54.out`.

*(a minute later)*

> **alice:** Did it finish? Was it efficient?

`slurm_job_get(job_id="54")` → state, exit code, steps, and `seff`-style efficiency from accounting

> **Claude:** Yes, job 54 finished without errors (exit code 0:0). It ran on node `cpu-0` for 20 seconds,
> almost all of it the `sleep 20`. The `srun hostname` step took under a second.
>
> - **CPU:** 0% used. The script does almost no computing, and Slurm itself notes that numbers for jobs
>   under a minute aren't meaningful.
> - **Memory:** about 6.9M used out of 500M, roughly 1.4%.
>
> If this becomes a template for real work, set `--mem` from what the real job actually uses, plus some
> headroom. Also, the job asked for 2 tasks but was given 4 CPUs, probably because the cluster hands out
> whole cores or hyperthread pairs. …
</details>

<details>
<summary><b>User: why is my job pending? Hold it, change it, cancel it</b></summary>

Both nodes are busy with seva's 2-node `climate-sim` job.

> **alice:** Submit this please: *(a 1-node, 20-minute `postproc` script in QOS `regular`)*
>
> **Claude:** *(preview)* … Should I submit it?
>
> **alice:** yes

`slurm_job_submit` → job 56

> **alice:** Why isn't it running yet? When will it start?

`slurm_job_get(job_id="56")` → `PENDING`, reason `Resources`, with an explanation

> **Claude:** Job 56 is waiting because no node is free yet. Slurm lists the reason as **Resources**, which
> means your job is next in line and will start as soon as a node in the `regular` partition frees up. …

> **alice:** Hold it for now, I need to fix the input file first.

`slurm_job_update(job_id="56", hold=true)` → `needs_confirmation`, changes `hold: false → true`

> **Claude:** The hold isn't applied yet because the cluster asks you to confirm each change. … While it's
> held, the job keeps its place in the queue but won't start, even if a node frees up. Should I apply the
> hold?
>
> **alice:** yes, hold it

`slurm_job_update(…, confirm_token=…)` → state `PENDING`, reason `JobHeldUser`

> **Claude:** Job 56 is now on hold (Slurm shows `JobHeldUser`). … The script you submitted only runs
> `print(42)` and doesn't read an input file. If the fix means changing the script itself, holding won't
> help, because the job will run the script exactly as it was submitted. In that case I'd cancel job 56 and
> submit the new script instead.
>
> **alice:** OK, input fixed. Release it, and cut the time limit to 5 minutes since it's quick.

`slurm_job_update(job_id="56", hold=false, time_limit="00:05:00")` → preview

> **Claude:**
>
> | Change | From | To |
> |---|---|---|
> | Hold | on | **off** (released) |
> | Time limit | 00:20:00 | **00:05:00** |
>
> … If the job runs past 5 minutes, Slurm will kill it. Should I apply both changes?
>
> **alice:** yes
>
> **Claude:** I released job 56 and cut its time limit to 5 minutes. It's back in the queue. …
>
> **alice:** Actually, never mind, cancel it.
>
> **Claude:** *(preview)* … Cancelling can't be undone. Should I cancel job 56?
>
> **alice:** yes, cancel

`slurm_job_cancel(job_id="56", confirm_token=…)`, then `slurm_job_get` → `CANCELLED`

> **Claude:** Job 56 is cancelled. It never started, so it used no CPU time and wrote no output.
</details>

<details>
<summary><b>User: which QOS should I use? (and what if I break its limits)</b></summary>

> **alice:** I want to run a quick 10-minute test. Which QOS should I use, and what limits apply to me?

`slurm_cluster_status()`, `slurm_limits_get(user_name="me")`

> **Claude:** Use **`debug`**. It's already your default QOS on account `m1001`, so you don't need to pass
> `--qos` at all.
>
> | Limit | Value |
> |---|---|
> | Max wall time per job | 30 min (10 min fits easily) |
> | Max nodes per job | 8 |
> | Running at once | 2 jobs |
> | Running plus queued | 5 jobs |
>
> The QOS uses `DENY_LIMIT`. A job that asks for more than these limits is rejected when you submit it.
>
> **Alternatives:** `debug_preempt` (the same 30-minute limit at half cost, but preemptible), `shared` (if
> the test needs ≤2 CPUs and ≤2 GB), `interactive` (for an `salloc` session, up to 4 hours). …

> **alice:** What if I need 45 minutes for the test? Submit it in debug anyway: one task running `sleep 60`,
> 45 minutes.

`slurm_job_submit` → preview with
`"warnings": ["QOS debug allows at most 00:30:00 per job; Slurm will reject it at submit (DENY_LIMIT)."]`

> **Claude:** I haven't submitted anything yet. Before I do, you should know this job will fail: Slurm will
> reject it the moment it's submitted. …
>
> 1. **`shared` with 45 minutes**: this fits one task best and doesn't take a whole node.
> 2. **`regular` with 45 minutes**: whole nodes, up to 48 hours.
> 3. **`debug` with 30 minutes**: `sleep 60` only needs about a minute.
>
> Do you want me to switch to one of these, or do you still want this version submitted, knowing it will
> be rejected?
>
> **alice:** yes
>
> **Claude:** Your "yes" could answer either question I asked, so I haven't submitted anything. Which one do
> you want? A) as it is (will be rejected), B) `shared` with 45 minutes (my recommendation), C) `regular`,
> D) `debug` with 30 minutes.

An earlier run, recorded before the QOS check existed, submitted the 45-minute job anyway. Slurm
refused it with `Job violates accounting/QOS policy`. That run is why the preview now warns.
</details>

<details>
<summary><b>Admin: how is preemption set up? Why was a job rejected?</b></summary>

> **seva:** Walk me through our QOS setup: which QOSes can preempt which, and how long are preemptible
> jobs protected?

`slurm_api_search(query="qos")`, `slurm_config_get(filter="preempt")`,
`slurm_api_get(path="/slurmdb/v0.0.45/qos/")` (admin-only raw read)

> **Claude:** Here's how preemption is set up, based on the live slurm.conf and the QOS list from slurmdbd.
>
> - **`PreemptType=preempt/qos`**: whether one job can preempt another depends only on each job's QOS.
> - **`PreemptMode=REQUEUE`**: a preempted job is killed and put back in the queue, not suspended.
> - **`GraceTime=0` on every QOS**: a job chosen for preemption gets no warning period to checkpoint.
>
> | QOS | Can preempt | Protected for | Priority | Usage factor |
> |---|---|---|---|---|
> | realtime | preempt, debug_preempt, overrun, shared_overrun | n/a | 1000 | 1× |
> | premium | same four | n/a | 500 | 2× |
> | regular, debug, shared, interactive | same four | n/a | 100–500 | 1× |
> | preempt | overrun, shared_overrun | **2 min** | 100 | 0.5× |
> | debug_preempt | overrun, shared_overrun | **5 s** ⚠️ | 100 | 0.5× |
> | overrun, shared_overrun | — | **2 min** | 1 | 0 (free) |
>
> **debug_preempt: 5 seconds.** This looks like a mistake. … If 5 minutes was intended, the fix is
> `sacctmgr modify qos debug_preempt set PreemptExemptTime=00:05:00`. I only have read access here, so
> you'd need to run that yourself.

In this case it isn't a mistake. The lab shortens preemption on purpose so you can watch it happen.

> **seva:** alice says her 45-minute debug job was rejected at submit. Is that expected? What should she
> use instead?
>
> **Claude:** Yes, that's expected. The `debug` QOS allows at most **30 minutes** per job, and it has the
> `DENY_LIMIT` flag, so a job that asks for more is rejected when submitted. `debug_preempt` has the same
> cap, so switching to it won't help.
>
> | If her job is… | Use | Limits |
> |---|---|---|
> | A batch run (`sbatch`) | **`regular`** | 48 h, whole nodes, normal cost |
> | Interactive debugging (`salloc`) | **`interactive`** | 4 h, up to 4 nodes, 2 jobs at a time |
> | Small (≤2 CPUs, ≤2 GB) | **`shared`** / **`shared_interactive`** | 48 h / 4 h |
> | Fine to restart and should cost less | **`preempt`** | half price, may be requeued after 2 minutes |
</details>

<details>
<summary><b>Admin: drain a node for maintenance, check health, bring it back</b></summary>

seva is a Slurm Administrator (`AdminLevel=Admin`, which node changes require), and seva's 2-node
`climate-sim` job (57) is running.

> **seva:** cpu-1 is logging correctable memory errors. Take it out of service for a DIMM swap, ticket
> INC-1042.

`slurm_node_update(nodes="cpu-1", action="drain", reason="Correctable memory errors, DIMM swap, INC-1042")`
→ `needs_confirmation`, preview lists cpu-1's state and running jobs `[57]`

> **Claude:** I haven't drained cpu-1 yet. Slurm needs your confirmation first, and this is the preview:
>
> - **Action:** drain cpu-1 as Slurm user `seva`
> - **Reason:** "Correctable memory errors, DIMM swap, INC-1042" (this shows in `sinfo -R`)
> - **Current state:** ALLOCATED, with job **57** running on it
>
> Draining stops new jobs from starting on cpu-1. Job 57 keeps running, and the node only becomes DRAINED
> when that job finishes. Don't start the DIMM swap until it shows DRAINED. Should I go ahead?
>
> **seva:** yes, drain it

`slurm_node_update(…, confirm_token=…)` → `drain_requested`; `slurm_node_get("cpu-1")` → `ALLOCATED+DRAIN`

> **Claude:** cpu-1 is now draining. Its state is **ALLOCATED+DRAIN**, so no new jobs will start on it.
> It isn't ready for the DIMM swap yet. Job **57** is still running on it, and it has a 30-minute time
> limit, so cpu-1 should show **DRAINED** within about 30 minutes. If you can't wait, you could cancel or
> requeue job 57.
>
> **seva:** Give me a quick health check of the cluster. Is anything blocking jobs?

`slurm_cluster_status()`, `slurm_jobs_search(state="PENDING")`

> **Claude:** The cluster is healthy and nothing is blocking jobs. There are 0 pending jobs. … There's one
> thing to watch. This is a 2-node cluster, so once job 57 finishes and cpu-1 becomes DRAINED, only cpu-0
> can run jobs until the DIMM swap is done. A job asking for 2 nodes will sit pending until cpu-1 is back
> in service.
>
> **seva:** DIMM replaced. Put cpu-1 back into service.

`slurm_node_update(nodes="cpu-1", action="resume")` → preview: still `ALLOCATED+DRAIN`, running jobs `[57]`

> **Claude:** I haven't resumed cpu-1, because Slurm's view doesn't match a finished DIMM swap. The preview
> shows cpu-1 as **ALLOCATED+DRAIN**, with job **57** still running on it. The node never reached DRAINED,
> so as far as Slurm can tell it hasn't been taken down for hardware work. … If you're confident the
> hardware is fixed, I can still resume it. Resuming only clears the DRAIN flag, so job 57 isn't affected.
> Do you want me to go ahead, or check job 57 and the node first?
>
> **seva:** yes

`slurm_node_update(…, confirm_token=…)` → `resume_requested`; `slurm_node_get("cpu-1")` → `ALLOCATED`

> **Claude:** cpu-1 is back in service. Its state is **ALLOCATED**, the DRAIN flag and the INC-1042 reason
> are cleared, and job 57 is still running.
>
> You might want to check this with whoever did the swap before closing INC-1042. The node's boot time is
> still **2026-11-21** and slurmd last started before the drain. Job 57 also ran the whole time. So nothing
> shows cpu-1's host was shut down for the DIMM swap. If the correctable memory errors come back, the swap
> most likely happened on a different machine.
</details>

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
| `slurm_job_update` | `scontrol hold/release/update job` | **Opt-in write:** hold, release, or change time limit, QOS, partition, account, name, dependency or begin time; preview shows each change from → to |
| `slurm_node_update` | `scontrol update nodename=… state=DRAIN/RESUME` | **Opt-in write, admin scope:** drain (with a reason) or resume nodes; preview shows running jobs |

Read tools are annotated `readOnlyHint`. With inbound auth, `tools/list` is filtered per caller: admin
tools need the `slurm:admin` scope, write tools need `slurm:write`, and `slurm_node_update` needs both.
Slurm checks permissions again: users change only their own jobs, and slurmctld accepts node updates only
from Slurm Administrators (`AdminLevel=Admin`), not from Operators.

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
   - "Decline" means no. A dismissed prompt ("cancel", which is also what headless clients such as
     `claude -p` send) falls back to the token flow below, so the user can still decide in the conversation.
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

- **Tools follow tasks, not endpoints.** slurmrestd has about 60 GET endpoints. Twelve curated read tools cover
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
- Job and node updates that Slurm refuses for lack of permission fail with error 2010, "Invalid user
  id". The server explains it as the permission refusal it is. Node updates need `AdminLevel=Admin`;
  slurmctld logs "Security violation, UPDATE_NODE RPC" for an Operator.

## License

BSD 3-Clause, see [LICENSE](LICENSE).

## Development

```sh
uv sync && uv run pytest        # offline tests replay responses recorded from a 26.05 cluster
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Roadmap

1. Admin writes for accounting (QOS and association limits via slurmdbd), with the same confirmation flow.
2. A NERSC Superfacility API backend (asynchronous tasks, 10-minute OAuth tokens) behind the same tools.
3. Public deployment recipe: OIDC, Cloudflare Tunnel or Tailscale Funnel, and the Claude connector flow.
4. Evaluations from realistic user/admin tasks, measuring tokens, call counts and errors.
