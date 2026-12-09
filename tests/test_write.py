"""Write tools: #SBATCH parsing, opt-in registration, and the confirmation gate."""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult

from slurm_rest_mcp import confirm, jobscript
from slurm_rest_mcp.server import create_server

from .test_tools import make

SCRIPT = """#!/bin/bash
#SBATCH --job-name=demo
#SBATCH -q debug -t 00:30:00
#SBATCH --nodes=1 --ntasks-per-node=2 -c2
#SBATCH --mem=2G
# a plain comment
srun hostname
#SBATCH --qos=regular
"""


# ---------------------------------------------------------------- parsing


def test_parse_maps_directives_and_stops_at_first_command():
    p = jobscript.parse(SCRIPT)
    assert p.job == {
        "name": "demo", "qos": "debug", "time_limit": {"set": True, "infinite": False, "number": 30},
        "nodes": "1", "tasks_per_node": 2, "cpus_per_task": 2,
        "memory_per_node": {"set": True, "infinite": False, "number": 2048},
    }  # the trailing "#SBATCH --qos=regular" comes after a command, so sbatch ignores it too


@pytest.mark.parametrize("line,key,val", [
    ("#SBATCH --gpus-per-node=4", "tres_per_node", "gres/gpu:4"),
    ("#SBATCH --gres=gpu:a100:2", "tres_per_node", "gres/gpu:a100:2"),
    ("#SBATCH -C 'gpu&hbm80g'", "constraints", "gpu&hbm80g"),
    ("#SBATCH -A m1001", "account", "m1001"),
    ("#SBATCH --array=1-10%2", "array", "1-10%2"),
    ("#SBATCH --no-requeue", "requeue", False),
])
def test_parse_forms(line, key, val):
    assert jobscript.parse(f"#!/bin/bash\n{line}\necho\n").job[key] == val


def test_parse_rejects_unsupported_and_bad_input():
    with pytest.raises(jobscript.ScriptError, match="--exclusive"):
        jobscript.parse("#!/bin/bash\n#SBATCH --exclusive\necho\n")
    with pytest.raises(jobscript.ScriptError, match="shebang"):
        jobscript.parse("#SBATCH -t 5\necho\n")
    with pytest.raises(jobscript.ScriptError, match="memory"):
        jobscript.parse("#!/bin/bash\n#SBATCH --mem=lots\n")


def test_confirm_token_binds_user_action_payload_and_expiry():
    c = confirm.Confirmer(b"k")
    t = c.mint("alice", "submit", {"x": 1}, now=1000)
    assert c.check(t, "alice", "submit", {"x": 1}, now=1100) is None
    assert "does not match" in c.check(t, "alice", "submit", {"x": 2}, now=1100)
    assert "does not match" in c.check(t, "bob", "submit", {"x": 1}, now=1100)
    assert "does not match" in c.check(t, "alice", "cancel", {"x": 1}, now=1100)
    assert "expired" in c.check(t, "alice", "submit", {"x": 1}, now=1000 + 301)


# ---------------------------------------------------------------- tools


async def test_write_tools_absent_unless_enabled(key_file, slurmrestd):
    async with Client(create_server(make(key_file))) as c:
        assert not {"slurm_job_submit", "slurm_job_cancel"} & {t.name for t in await c.list_tools()}
    async with Client(create_server(make(key_file, enable_write=True))) as c:
        tools = {t.name: t for t in await c.list_tools()}
    assert tools["slurm_job_cancel"].annotations.destructive_hint is True
    assert tools["slurm_job_submit"].annotations.read_only_hint is False


async def test_submit_two_step_with_token(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:  # no elicitation handler -> token flow
        first = (await c.call_tool("slurm_job_submit", {"script": SCRIPT})).structured_content
        assert first["status"] == "needs_confirmation"
        assert first["preview"]["qos"] == "debug" and first["preview"]["as_slurm_user"] == "alice"
        assert not any(call.request.method == "POST" for call in slurmrestd.calls)

        tampered = await c.call_tool("slurm_job_submit", {"script": SCRIPT.replace("demo", "evil"),
                                                          "confirm_token": first["confirm_token"]},
                                     raise_on_error=False)
        assert tampered.is_error and "does not match" in tampered.content[0].text

        done = (await c.call_tool("slurm_job_submit", {"script": SCRIPT,
                                                       "confirm_token": first["confirm_token"]})).structured_content
    assert done == {"status": "submitted", "job_id": "77", "next": "slurm_job_get job_id=77"}
    post = [call.request for call in slurmrestd.calls if call.request.method == "POST"]
    assert len(post) == 1
    body = json.loads(post[0].content)
    assert body["script"] == SCRIPT
    assert body["job"]["qos"] == "debug" and body["job"]["time_limit"]["number"] == 30
    assert body["job"]["current_working_directory"] == "/home/alice"
    assert "USER=alice" in body["job"]["environment"]
    assert post[0].headers["X-SLURM-USER-NAME"] == "alice"


async def test_submit_with_elicitation_accept_and_decline(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    asked = []

    async def yes(message, response_type, params, ctx):
        asked.append(message)
        return response_type(value=True)

    async def no(message, response_type, params, ctx):
        return ElicitResult(action="decline")

    async with Client(srv, elicitation_handler=no) as c:
        r = (await c.call_tool("slurm_job_submit", {"script": SCRIPT})).structured_content
    assert r["status"] == "declined"
    assert not any(call.request.method == "POST" for call in slurmrestd.calls)

    async with Client(srv, elicitation_handler=yes) as c:
        r = (await c.call_tool("slurm_job_submit", {"script": SCRIPT})).structured_content
    assert r["status"] == "submitted" and "qos: debug" in asked[0]


async def test_submit_rejects_unsupported_directive(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:
        r = await c.call_tool("slurm_job_submit", {"script": "#!/bin/bash\n#SBATCH --exclusive\nhostname\n"},
                              raise_on_error=False)
    assert r.is_error and "would be ignored by slurmrestd" in r.content[0].text


async def test_cancel_flow(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:
        first = (await c.call_tool("slurm_job_cancel", {"job_id": "29"})).structured_content
        assert first["status"] == "needs_confirmation"
        assert "belongs to root" in first["preview"]["note"]  # fixture job 29 is root's; caller is alice
        done = (await c.call_tool("slurm_job_cancel", {"job_id": "29",
                                                       "confirm_token": first["confirm_token"]})).structured_content
        assert done["status"] == "cancel_requested"
        gone = await c.call_tool("slurm_job_cancel", {"job_id": "99999"}, raise_on_error=False)
        assert gone.is_error and "not in the queue" in gone.content[0].text
    assert [c.request.method for c in slurmrestd.calls if c.request.method != "GET"] == ["DELETE"]


async def test_read_tools_stay_get_only_with_writes_enabled(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:
        for tool, args in [("slurm_cluster_status", {}), ("slurm_jobs_search", {}), ("slurm_job_get", {"job_id": "29"})]:
            await c.call_tool(tool, args)
    assert {call.request.method for call in slurmrestd.calls} == {"GET"}


async def test_cancel_permission_denied_is_not_reported_as_success(key_file, slurmrestd):
    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv) as c:
        first = (await c.call_tool("slurm_job_cancel", {"job_id": "28"})).structured_content
        r = await c.call_tool("slurm_job_cancel", {"job_id": "28", "confirm_token": first["confirm_token"]},
                              raise_on_error=False)
    assert r.is_error and "Access/permission denied" in r.content[0].text


EXAMPLES = sorted((__import__("pathlib").Path(__file__).parent.parent / "examples" / "jobs").glob("*.sbatch"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_example_job_scripts_parse(path):
    p = jobscript.parse(path.read_text())
    assert p.job.get("name") and p.time_minutes


def test_nersc_example_passes_site_policy():
    from slurm_rest_mcp.profiles import get_profile

    path = next(p for p in EXAMPLES if p.name == "nersc-perlmutter-gpu.sbatch")
    j = jobscript.parse(path.read_text()).job
    warnings = get_profile("nersc").check({
        "constraint": j.get("constraints"), "account": j.get("account"), "qos": j.get("qos"),
        "nodes": int(j["nodes"]), "time_minutes": j["time_limit"]["number"],
        "ntasks_per_node": j.get("tasks_per_node"), "cpus_per_task": j.get("cpus_per_task"), "gpus_per_node": 4,
    })
    assert warnings == []


async def test_dismissed_prompt_falls_back_to_token_flow(key_file, slurmrestd):
    """Headless clients (e.g. `claude -p`) advertise elicitation but answer every prompt with "cancel"."""
    async def dismiss(message, response_type, params, ctx):
        return ElicitResult(action="cancel")

    srv = create_server(make(key_file, enable_write=True))
    async with Client(srv, elicitation_handler=dismiss) as c:
        r = (await c.call_tool("slurm_job_submit", {"script": SCRIPT})).structured_content
        assert r["status"] == "needs_confirmation" and r["confirm_token"]
        done = (await c.call_tool("slurm_job_submit", {"script": SCRIPT, "confirm_token": r["confirm_token"]}))
    assert done.structured_content["status"] == "submitted"
