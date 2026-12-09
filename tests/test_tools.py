from __future__ import annotations

import hashlib
import json

import jwt
import pytest
from fastmcp import Client

from slurm_rest_mcp import fmt, reasons
from slurm_rest_mcp.config import Config
from slurm_rest_mcp.server import _parse_walltime, create_server

from .conftest import KEY, URL, fixture


def make(key_file, **kw) -> Config:
    base = dict(rest_url=URL, jwt_key_file=key_file, slurm_user="alice")
    return Config(**(base | kw))


async def call(server, tool, **args):
    async with Client(server) as c:
        r = await c.call_tool(tool, args, raise_on_error=False)
        return r.is_error, (r.structured_content if not r.is_error else r.content[0].text)


# ---------------------------------------------------------------- formatting


def test_num_and_units():
    assert fmt.num({"set": True, "infinite": False, "number": 5}) == 5
    assert fmt.num({"set": False, "infinite": True, "number": 0}) == "UNLIMITED"
    assert fmt.num({"set": False, "infinite": False, "number": 0}) is None
    assert fmt.limit_minutes({"set": True, "infinite": False, "number": 90}) == "01:30:00"
    assert fmt.hms(90061) == "1-01:01:01"
    assert fmt.mb(4096) == "4G" and fmt.size_bytes(524288) == "512K"


def test_job_detail_pending_uses_estimates():
    d = fmt.job_detail(fixture("job_pending")["jobs"][0])
    assert d["state"] == "PENDING" and d["reason"] == "Resources"
    assert "expected_start" in d and "end_time" not in d


def test_node_memory_excludes_specialized():
    n = fmt.node_row(fixture("nodes")["nodes"][0])
    assert n["memory"] == "4G" and n["cpus"] == "4"


def test_reasons():
    assert "not free yet" in reasons.explain("Resources")["meaning"]
    assert "QOS" in reasons.explain("QOSMaxJobsPerUserLimit")["meaning"]
    assert "will not start" in reasons.explain("QOSMaxWallDurationPerJobLimit")["meaning"]
    assert "starts when" in reasons.explain("AssocGrpCPULimit")["meaning"]
    assert reasons.explain("None") is None


@pytest.mark.parametrize("s,m", [("30", 30), ("1:00:00", 60), ("2-00:00:00", 2880), ("10:30", 11)])
def test_walltime(s, m):
    assert _parse_walltime(s) == m


# ---------------------------------------------------------------- tools


async def test_tools_listed_without_admin(key_file, slurmrestd):
    async with Client(create_server(make(key_file))) as c:
        names = {t.name for t in await c.list_tools()}
        tools = await c.list_tools()
    assert "slurm_job_get" in names and "slurm_api_get" not in names
    assert all(t.annotations.read_only_hint for t in tools)


async def test_cluster_status(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file)), "slurm_cluster_status")
    assert not err
    assert out["cluster"] == "slurm-lab" and out["api_version"] == "v0.0.45"
    assert out["you"] == {"slurm_user": "alice", "admin_tools": False}


async def test_minted_token_identifies_caller(key_file, slurmrestd):
    await call(create_server(make(key_file)), "slurm_partitions_list")
    req = slurmrestd.calls.last.request
    assert req.headers["X-SLURM-USER-NAME"] == "alice"
    claims = jwt.decode(req.headers["X-SLURM-USER-TOKEN"], KEY, algorithms=["HS256"])
    assert claims["sun"] == "alice" and claims["exp"] - claims["iat"] <= 300


async def test_only_get_requests(key_file, slurmrestd):
    srv = create_server(make(key_file, local_admin=True))
    for tool, args in [("slurm_cluster_status", {}), ("slurm_jobs_search", {}), ("slurm_api_search", {"query": "tres"})]:
        await call(srv, tool, **args)
    assert {c.request.method for c in slurmrestd.calls} == {"GET"}


async def test_jobs_search_filters(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file)), "slurm_jobs_search", state="pending")
    assert not err and [r["job_id"] for r in out["items"]] == [29]


async def test_job_get_pending_explains(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file)), "slurm_job_get", job_id="29")
    assert not err and out["pending_explanation"]["reason"] == "Resources"


async def test_job_get_falls_back_to_accounting(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file)), "slurm_job_get", job_id="27")
    assert not err and out["source"].startswith("slurmdbd") and "efficiency" in out


async def test_job_get_unknown_is_actionable(key_file, slurmrestd):
    err, text = await call(create_server(make(key_file)), "slurm_job_get", job_id="99999")
    assert err and "slurm_jobs_history" in text


async def test_history_state_filter_and_time(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file)), "slurm_jobs_history",
                          state="completed", start="2026-12-01T00:00:00Z", limit=2)
    assert not err and out["returned"] <= 2 and set(out["summary_by_state"]) == {"COMPLETED"}
    assert slurmrestd.calls.last.request.url.params["start_time"] == "1796083200"
    err, text = await call(create_server(make(key_file)), "slurm_jobs_history", start="last tuesday")
    assert err and "now-2days" in text


async def test_batch_draft_checks_cluster(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file)), "slurm_batch_script_draft",
                          command="srun ./a", time_limit="03:00:00", constraint="gpu")
    assert not err and "#SBATCH --time=03:00:00" in out["script"]
    joined = " ".join(out["warnings"])
    assert "PartitionTimeLimit" in joined and "BadConstraints" in joined


async def test_nersc_profile_warns(key_file, slurmrestd):
    err, out = await call(create_server(make(key_file, site="nersc")), "slurm_batch_script_draft",
                          command="srun ./a", time_limit="60")
    assert not err
    joined = " ".join(out["warnings"])
    assert "--constraint is required" in joined and "--account" in joined and "debug" in joined


async def test_admin_api_get_rejects_traversal(key_file, slurmrestd):
    srv = create_server(make(key_file, local_admin=True))
    err, text = await call(srv, "slurm_api_get", path="/slurm/v0.0.45/../../etc/passwd")
    assert err and "not allowed" in text
    err, out = await call(srv, "slurm_api_search", query="tres")
    assert not err and out["matches"][0]["path"] == "/slurmdb/v0.0.45/tres/"


# ---------------------------------------------------------------- inbound auth


async def test_token_auth_maps_user_and_scopes(key_file, slurmrestd, tmp_path):
    tokens = tmp_path / "tokens.json"
    tokens.write_text(json.dumps([
        {"name": "bob-laptop", "sha256": hashlib.sha256(b"bob-secret").hexdigest(), "slurm_user": "bob",
         "scopes": ["slurm:read"]},
        {"name": "ops", "sha256": hashlib.sha256(b"ops-secret").hexdigest(), "slurm_user": "opsadmin",
         "scopes": ["slurm:read", "slurm:admin"]},
    ]))
    srv = create_server(make(key_file, auth="tokens", tokens_file=str(tokens)))
    app = srv.http_app(path="/mcp", stateless_http=True)

    import httpx
    from fastmcp.client.transports import StreamableHttpTransport

    def transport(tok):
        return StreamableHttpTransport(
            "http://testserver/mcp", headers={"Authorization": f"Bearer {tok}"},
            httpx_client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **kw),
        )

    async with app.router.lifespan_context(app):
        async with Client(transport("bob-secret")) as c:
            names = {t.name for t in await c.list_tools()}
            status = (await c.call_tool("slurm_cluster_status", {})).structured_content
        assert "slurm_api_get" not in names and status["you"]["slurm_user"] == "bob"
        async with Client(transport("ops-secret")) as c:
            assert "slurm_api_get" in {t.name for t in await c.list_tools()}
        with pytest.raises(Exception):
            async with Client(transport("wrong")) as c:
                await c.list_tools()


async def test_host_header_guard(key_file, slurmrestd):
    import httpx

    from slurm_rest_mcp.__main__ import build_http_app

    cfg = make(key_file, allowed_hosts=["mcp.example.org"])
    app = build_http_app(create_server(cfg), cfg)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as h:
            ok = await h.post("/mcp", headers={"Host": "mcp.example.org"}, json={})
            bad = await h.post("/mcp", headers={"Host": "evil.example"}, json={})
    assert bad.status_code == 421 and ok.status_code != 421
