# Changelog

## 0.2.0 (unreleased)

### Added
- `slurm_job_update` (hold, release, time limit, QOS, partition, account, name, comment, dependency,
  begin time) and `slurm_node_update` (drain/resume; needs `slurm:write` and `slurm:admin`), with
  from → to previews and the same confirmation flow.
- Submission and drafting warn when a job breaks its QOS's per-job wall-time or node limits, or uses a
  QOS the user's associations don't include.
- A dismissed confirmation prompt (`cancel`, which headless clients send) falls back to the in-chat
  token flow; `decline` still means no. Confirmation answers are logged.
- Slurm error 2010 ("Invalid user id") is explained as the permission refusal it is.
- Example conversations recorded against the lab cluster, in the README.
- `slurm_job_submit` and `slurm_job_cancel` (opt-in with `MCP_ENABLE_WRITE=1` and the `slurm:write`
  scope), each gated by human confirmation: MCP elicitation where the client supports it
  (2025-11-25 server requests with `MCP_STATEFUL=1`, or 2026-07-28 multi-round-trip results),
  otherwise a single-use, payload-bound confirmation token.
- `#SBATCH` parsing for submissions (slurmrestd ignores directives); unsupported options are rejected.
- `slurm-rest-mcp token` to create client tokens and their hashed tokens-file entries.
- Documentation: setup guide, user guide, examples (client configs, env files, job scripts),
  SECURITY.md, CONTRIBUTING.md, CI.
- Example Kubernetes manifest with ClusterIP Service, NetworkPolicy and TLS Ingress.

### Security
- Host/Origin checking (DNS-rebinding protection) is always on in HTTP mode.
- Refuses unauthenticated HTTP on non-loopback addresses; no `root` default identity;
  never acts as `root`/`slurm` or an invalid user name.
- Job IDs and node names are validated; client paths cannot contain dot segments or escapes.
- The confirmation preview shows the whole script and its SHA-256; scripts capped at 64 KiB.
- OIDC identity comes only from the configured claim; a missing token is rejected.
- Error details masked; audit log JSON-encoded; forwarded headers trusted only from configured proxies.

### Fixed
- A refused cancel (slurmrestd returns HTTP 200 with the error in `status[]`) was reported as success.
- Limit reasons that apply to the job itself (e.g. `QOSMaxWallDurationPerJobLimit`) said "wait";
  they now say the job will not start as submitted. Advice referred to tools that do not exist.

## 0.1.0

- Read-only tools for jobs, history, nodes, partitions, reservations, fair-share, limits and
  configuration; batch-script drafting with live and site-policy checks; admin-scoped raw GET and
  OpenAPI search; hashed-token and OIDC inbound auth; per-caller Slurm JWTs; NERSC site profile.
