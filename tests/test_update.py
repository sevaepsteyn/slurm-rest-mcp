"""slurm_job_update (hold/release/modify) and slurm_node_update (drain/resume)."""

from __future__ import annotations

import json

from fastmcp import Client

from slurm_rest_mcp.server import create_server

from .test_tools import make


def posts(router, path_end):
    return [json.loads(c.request.content) for c in router.calls
            if c.request.method == "POST" and c.request.url.path.endswith(path_end)]


async def test_hold_two_step(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:
        first = (await c.call_tool("slurm_job_update", {"job_id": "29", "hold": True})).structured_content
        assert first["status"] == "needs_confirmation"
        assert first["preview"]["changes"] == {"hold": {"from": False, "to": True}}
        assert not posts(slurmrestd, "/job/29")
        done = (await c.call_tool("slurm_job_update", {"job_id": "29", "hold": True,
                                                       "confirm_token": first["confirm_token"]})).structured_content
    assert done["status"] == "updated"
    assert posts(slurmrestd, "/job/29") == [{"hold": True}]


async def test_update_fields_and_preview(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:
        first = (await c.call_tool("slurm_job_update", {"job_id": "29", "time_limit": "00:05:00", "qos": "debug",
                                                        "begin": "now"})).structured_content
        ch = first["preview"]["changes"]
        assert ch["time_limit"] == {"from": "00:10:00", "to": "00:05:00"} and ch["qos"]["to"] == "debug"
        await c.call_tool("slurm_job_update", {"job_id": "29", "time_limit": "00:05:00", "qos": "debug",
                                               "begin": "now", "confirm_token": first["confirm_token"]})
    body = posts(slurmrestd, "/job/29")[0]
    assert body["time_limit"]["number"] == 5 and body["qos"] == "debug" and body["begin_time"]["number"] > 0


async def test_update_needs_a_change_and_a_valid_id(key_file, slurmrestd):
    async with Client(create_server(make(key_file, enable_write=True))) as c:
        r = await c.call_tool("slurm_job_update", {"job_id": "29"}, raise_on_error=False)
        assert r.is_error and "Nothing to change" in r.content[0].text
        r = await c.call_tool("slurm_job_update", {"job_id": "../29", "hold": True}, raise_on_error=False)
        assert r.is_error and "Invalid job id" in r.content[0].text


async def test_update_refusal_is_explained(key_file, slurmrestd):
    async with Client(create_server(make(key_file, enable_write=True))) as c:
        first = (await c.call_tool("slurm_job_update", {"job_id": "28", "hold": True})).structured_content
        r = await c.call_tool("slurm_job_update", {"job_id": "28", "hold": True,
                                                   "confirm_token": first["confirm_token"]}, raise_on_error=False)
    assert r.is_error and "permission denied" in r.content[0].text


async def test_node_tool_needs_write_and_admin(key_file, slurmrestd):
    for kw, present in [({"enable_write": True}, False), ({"local_admin": True}, False),
                        ({"enable_write": True, "local_admin": True}, True)]:
        async with Client(create_server(make(key_file, **kw))) as c:
            assert ("slurm_node_update" in {t.name for t in await c.list_tools()}) is present


async def test_drain_needs_reason_then_drains(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True, local_admin=True))
    async with Client(srv) as c:
        r = await c.call_tool("slurm_node_update", {"nodes": "cpu-0", "action": "drain"}, raise_on_error=False)
        assert r.is_error and "reason" in r.content[0].text
        first = (await c.call_tool("slurm_node_update", {"nodes": "cpu-0", "action": "drain",
                                                         "reason": "DIMM errors"})).structured_content
        assert first["preview"]["nodes"][0]["node"] == "cpu-0"
        done = (await c.call_tool("slurm_node_update", {"nodes": "cpu-0", "action": "drain", "reason": "DIMM errors",
                                                        "confirm_token": first["confirm_token"]})).structured_content
    assert done == {"status": "drain_requested", "nodes": ["cpu-0"], "next": "slurm_nodes_search state=DRAIN"}
    assert posts(slurmrestd, "/node/cpu-0") == [{"state": ["DRAIN"], "reason": "DIMM errors"}]


async def test_resume_warns_and_reports_partial_failure(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True, local_admin=True))
    async with Client(srv) as c:
        first = (await c.call_tool("slurm_node_update", {"nodes": "cpu-1, cpu-0", "action": "resume"})).structured_content
        assert any("not drained" in n for n in first["preview"]["notes"])
        done = (await c.call_tool("slurm_node_update", {"nodes": "cpu-1, cpu-0", "action": "resume",
                                                        "confirm_token": first["confirm_token"]})).structured_content
        assert done["nodes"] == ["cpu-0"] and "invalid state transition" in done["failed"]["cpu-1"]
        r = await c.call_tool("slurm_node_update", {"nodes": "nosuch", "action": "resume"}, raise_on_error=False)
        assert r.is_error and "Unknown node" in r.content[0].text


def test_qos_per_job_limits():
    from slurm_rest_mcp.server import _qos_warnings

    q = {"name": "debug", "flags": ["DENY_LIMIT"], "limits": {"max": {
        "wall_clock": {"per": {"job": {"set": True, "infinite": False, "number": 30}}},
        "tres": {"per": {"job": [{"type": "node", "count": 8}]}}}}}
    assert _qos_warnings(q, 20, 1) == []
    w = _qos_warnings(q, 45, 9)
    assert "at most 00:30:00" in w[0] and "reject it at submit" in w[0] and "8 node" in w[1]
    q["flags"] = []
    assert "pend forever" in _qos_warnings(q, 45, 1)[0]
