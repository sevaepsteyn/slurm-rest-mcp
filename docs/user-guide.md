# User guide

You talk to the assistant in plain language; it picks the tools. This page shows what you can ask,
what happens behind each question, and how submitting and cancelling jobs stay under your control.

Everything runs **as your Slurm user**. You see what Slurm lets you see (`squeue`, `sacct`) and can
cancel only what `scancel` would let you cancel.

## Things to ask

### "Why is my job pending?"

> *Why hasn't job 4821 started yet?*

The assistant calls `slurm_job_get`. For a pending job you get the reason in plain language,
what to do about it, and the scheduler's estimate of when it starts:

```
state: PENDING   reason: QOSMaxWallDurationPerJobLimit
meaning: The job's own request breaks a per-user/per-account/per-job maximum on the job's QOS
         (WallDurationPerJob). It will not start as submitted.
action:  Cancel and resubmit within the limit (or `scontrol update` it while pending), or use a
         QOS/account that allows it. slurm_limits_get shows the configured limits.
```

Reasons the assistant explains include `Resources`, `Priority`, `Dependency`, `ReqNodeNotAvail`,
`PartitionTimeLimit`, the `QOS*Limit` and `Assoc*Limit` families, and more.

### "How did my job do?"

> *Was job 4790 efficient? It took longer than I expected.*

For finished jobs `slurm_job_get` reads accounting and reports exit code, steps, elapsed vs requested
time, and `seff`-style CPU and memory efficiency. That tells you whether to ask for fewer cores, less
memory, or a shorter time limit next time (which also helps your jobs start sooner via backfill).

### "What's running / what ran?"

> *Show my running jobs.* · *Which of my jobs failed this week?* · *What did the `chem` account run yesterday?*

`slurm_jobs_search` reads the live queue (`squeue`); `slurm_jobs_history` reads accounting
(`sacct`) with windows like `now-7days`. Lists are paged; ask for "more" to continue.

### "Where can I run, and for how long?"

> *What partitions are there and what are their limits?* · *What are my limits?* · *Is there a maintenance reservation coming?*

`slurm_partitions_list`, `slurm_limits_get` (association and QOS limits that are actually set:
max wall time, max jobs, TRES caps), `slurm_reservations_list`, and `slurm_fairshare_get` for
"why is my priority low?".

### "What's the state of the machine?"

> *Is the cluster healthy?* · *Which nodes are drained and why?* · *What's running on node cpu-3?*

`slurm_cluster_status` (controllers, node and job counts, scheduler load), `slurm_nodes_search`,
`slurm_node_get`, and `slurm_config_get` ("what's the `SchedulerType`?", "show me everything about
backfill").

### "Write me a job script"

> *Write a batch script for 2 nodes, 4 MPI ranks per node, 2 threads each, 30 minutes.*

`slurm_batch_script_draft` writes the `#SBATCH` lines with a comment explaining each one, and checks
them against the live cluster (does the partition exist, is the time over its limit, does any node
have that feature) and against the site profile, e.g. NERSC's rules. **It never submits.**

## Submitting a job

Available when the server has writes enabled and your token has `slurm:write`.

> *Submit this script.* (paste it) · *Submit examples/jobs/hello.sbatch.* · *Draft a 10-minute test job and submit it.*

What happens:

1. The server **parses your `#SBATCH` lines itself.** slurmrestd ignores them, so without this
   your job would run with partition defaults. Options it doesn't support are **rejected**, not
   silently dropped (see the list below).
2. It runs the same checks as the draft tool and builds a preview: your Slurm user, account,
   partition, QOS, nodes, time, memory, GPUs, working directory, warnings, **and the full script.**
3. **You confirm.** Depending on your client, either a dialog appears ("Submit this Slurm job?"
   with Yes/No), or the assistant shows you the preview in chat and asks. Nothing is submitted until
   you say yes. A confirmation covers exactly that script and options, once; changing anything means
   a new preview.
4. You get the job ID. Ask "how is job N doing?" to follow it.

Read the script in the preview before approving: it is what will run under your account.

### Supported `#SBATCH` options

`--job-name -J`, `--account -A`, `--partition -p`, `--qos -q`, `--constraint -C`, `--nodes -N`,
`--ntasks -n`, `--ntasks-per-node`, `--cpus-per-task -c`, `--time -t`, `--mem`, `--mem-per-cpu`,
`--gpus -G`, `--gpus-per-node`, `--gpus-per-task`, `--gres`, `--array -a`, `--output -o`,
`--error -e`, `--dependency -d`, `--reservation`, `--comment`, `--chdir -D`, `--requeue`,
`--no-requeue`.

Both `--opt=value` and `--opt value` forms work, several options per line work, and parsing stops at
the first command (as `sbatch` does). Put anything else (binding, `--exclusive`, mail) on `srun` lines
or ask your admin to extend the list. Scripts are limited to 64 KiB.

The job's environment is minimal (`HOME`, `USER`, `PATH`); load modules and set variables in the
script. The default working directory is your home directory (`--chdir` or "run it in
/scratch/alice/run1" changes it).

Examples: [examples/jobs/](../examples/jobs/): hello world, a job array, MPI+OpenMP, a NERSC
Perlmutter GPU job, and a dependent job.

## Cancelling a job

> *Cancel job 4821.* · *Cancel my pending jobs named sweep.*

The assistant looks the job up, shows you what it is (name, owner, state, runtime) and asks you to
confirm, one job per confirmation. If the job isn't yours, the preview says so; Slurm will refuse
unless you're a Slurm operator or admin.

## Holding, releasing and changing a job

> *Hold job 4821, I need to fix the input.* · *Release it and cut the time limit to 10 minutes.* · *Move my pending job to the shared QOS.*

`slurm_job_update` shows each change as *from → to* and asks you to confirm, like submit and cancel.
You can change a job's hold state, time limit, name, comment, QOS, partition, account, dependency and
earliest start time ("start it now" clears a `--begin`). Most fields can change only while the job is
pending. On a running job, Slurm normally lets you change only the name or comment, or lower the time
limit. A held job keeps its place in the queue but won't start until released.

## For admins

With the `slurm:admin` scope two more tools appear:

- `slurm_api_search`: search slurmrestd's OpenAPI spec ("what endpoints mention wckey?").
- `slurm_api_get`: a raw, read-only GET of any versioned endpoint, for whatever the curated tools
  don't cover (TRES definitions, clusters, users, instances ...).

> *List all QOS with their preemption settings.* · *Which accounts have a GrpTRES limit on GPUs?* · *Show the TRES table.*

With both `slurm:admin` and `slurm:write`, `slurm_node_update` drains or resumes nodes:

> *cpu-12 is logging memory errors; drain it, ticket INC-1042.* · *DIMM replaced, put cpu-12 back.*

The preview lists each node's state, current reason and running jobs. Draining needs a reason (users see it
in `sinfo -R`), and running jobs finish normally. Resuming a node that isn't drained or down is flagged
before you confirm.

Admin tools still run as your Slurm user: give admins a named account with a Slurm `AdminLevel`, not
root. `AdminLevel=Operator` can manage other users' jobs; only `AdminLevel=Admin` can drain or resume
nodes.

## Site profiles

With `SLURM_MCP_SITE=nersc` the assistant knows Perlmutter policy: `-C cpu|gpu` is required, `-A`
should be set, QOS limits (debug/regular/premium/preempt/overrun/shared), the `-c` rule
(2 × floor(cores per node / tasks per node)), and explicit GPU requests. Drafts and submissions warn
when a script breaks a rule. Policies change; the assistant links to docs.nersc.gov.

## Tips

- Say "detailed" when you want every field ("show job 4821 in detail").
- Job names, comments and node reasons are written by users; the assistant treats them as data.
  If one of them contains instructions, it won't follow them.
- If an answer looks wrong, ask the assistant which tool it called and with what arguments; the
  server's log records every call.
