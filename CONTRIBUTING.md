# Contributing

Issues and pull requests are welcome.

```sh
uv sync
uv run pytest            # offline: responses recorded from a Slurm 26.05 cluster, replayed with respx
```

Guidelines:

- **Tools follow tasks, not endpoints.** Before adding a tool, check whether a parameter on an
  existing tool, or the admin `slurm_api_get`, covers it. Each tool costs context in every conversation.
- **Small outputs.** Return the fields a person would look at, in the units `squeue`/`sacct` use,
  paged. Put the rest behind `response_format="detailed"`.
- **Errors say what to do next.**
- **Read tools never send anything but GET.** Anything that changes the cluster goes through
  `confirmed()` (human confirmation), needs `slurm:write`, and is off unless `MCP_ENABLE_WRITE=1`.
- **Validate anything that becomes part of a URL path** in the tool, not only in the client.
- New slurmrestd behaviour: record a real response into `tests/fixtures/<version>/` (scrub host names,
  IPs and user names) and add a test.
- Site profiles live in `profiles.py`; cite the site's documentation and the date you read it.

Site-specific deployment files (your manifest, tokens, keys, env files) stay out of git: copy
`deploy/k8s/slurm-rest-mcp.example.yaml` to `deploy/k8s/slurm-rest-mcp.yaml`, which is ignored.

Commit messages: imperative subject line, body explaining why.
