"""Offline tests: slurmrestd is replaced by respx routes serving responses recorded from a
Slurm 26.05 lab cluster (tests/fixtures/v0.0.45)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

FIX = Path(__file__).parent / "fixtures"
URL = "http://slurm.test:6820"
KEY = b"k" * 32


def fixture(name: str) -> dict:
    return json.loads((FIX / "v0.0.45" / f"{name}.json").read_text())


@pytest.fixture
def key_file(tmp_path):
    p = tmp_path / "jwt.key"
    p.write_bytes(KEY)
    return str(p)


@pytest.fixture
def slurmrestd():
    """Mock slurmrestd. Routes mirror the real API; unknown jobs get the real 404 body."""
    spec = {"paths": {p: {"get": {"summary": s}} for p, s in [
        ("/slurm/v0.0.45/jobs/", "get list of jobs"),
        ("/slurmdb/v0.0.45/tres/", "Get TRES info"),
        ("/slurm/v0.0.44/jobs/", "old"),
    ]}}
    with respx.mock(base_url=URL, assert_all_called=False) as r:
        r.get("/openapi/v3").mock(return_value=httpx.Response(200, json=spec))
        v = "/slurm/v0.0.45"
        db = "/slurmdb/v0.0.45"
        for path, name in [
            (f"{v}/ping/", "ping"), (f"{v}/diag/", "diag"), (f"{v}/jobs/", "jobs"),
            (f"{v}/jobs/state/", "jobs_state"), (f"{v}/nodes/", "nodes"), (f"{v}/partitions/", "partitions"),
            (f"{v}/reservations/", "reservations"), (f"{v}/shares", "shares"), (f"{v}/conf", "conf"),
            (f"{v}/job/29", "job_pending"), (f"{v}/job/28", "job_running"),
            (f"{db}/ping/", "ping"), (f"{db}/jobs/", "db_jobs"), (f"{db}/job/27", "db_job_27"),
            (f"{db}/associations/", "db_assoc"), (f"{db}/qos/", "db_qos"),
        ]:
            r.get(path).mock(return_value=httpx.Response(200, json=fixture(name)))
        r.get(f"{v}/job/27").mock(return_value=httpx.Response(404, json=fixture("job_missing")))
        r.get(f"{v}/job/99999").mock(return_value=httpx.Response(404, json=fixture("job_missing")))
        r.post(f"{v}/job/submit").mock(return_value=httpx.Response(
            200, json={"job_id": 77, "step_id": "batch", "job_submit_user_msg": "", "errors": [], "warnings": []}))
        r.delete(f"{v}/job/29").mock(return_value=httpx.Response(200, json={"errors": [], "warnings": []}))
        # Real 26.05 response when the caller may not cancel the job: HTTP 200, no "errors".
        r.delete(f"{v}/job/28").mock(return_value=httpx.Response(200, json={
            "status": [{"error": {"string": "Access/permission denied", "code": 2002,
                                  "message": "Access/permission denied"},
                        "step_id": "28", "job_id": {"set": True, "infinite": False, "number": 28},
                        "federation": {"sibling": ""}}], "errors": [], "warnings": []}))
        # Job and node updates; refusal bodies are the real 26.05 ones (the error is in errors[]).
        refused = {"results": None, "warnings": [], "errors": [{
            "description": "Job update requested failed", "error_number": 2010, "error": "Invalid user id",
            "source": "slurm_update_job2()"}]}
        r.post(f"{v}/job/29").mock(return_value=httpx.Response(200, json={"results": None, "errors": [], "warnings": []}))
        r.post(f"{v}/job/28").mock(return_value=httpx.Response(500, json=refused))
        r.post(f"{v}/node/cpu-0").mock(return_value=httpx.Response(200, json={"errors": [], "warnings": []}))
        r.post(f"{v}/node/cpu-1").mock(return_value=httpx.Response(500, json={"warnings": [], "errors": [{
            "description": "Failure to update node cpu-1", "error_number": 2180,
            "error": "Invalid node state transition", "source": "_update_node"}]}))
        r.get(f"{db}/job/99999").mock(return_value=httpx.Response(200, json={"jobs": [], "errors": [], "warnings": []}))
        yield r
