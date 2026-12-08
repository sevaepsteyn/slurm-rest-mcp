"""Turn slurmrestd's verbose JSON (data_parser v0.0.4x) into compact, agent-friendly dicts.

slurmrestd wraps most numbers as {"set": bool, "infinite": bool, "number": n}; a job
object has ~140 fields. Agents need ~15 of them, in units humans read.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

UNLIMITED = "UNLIMITED"


def num(v: Any, default: Any = None) -> Any:
    """Unwrap slurmrestd's {"set","infinite","number"} triple; pass plain values through."""
    if isinstance(v, dict) and "number" in v and ("set" in v or "infinite" in v):
        if v.get("infinite"):
            return UNLIMITED
        if not v.get("set", True):
            return default
        return v["number"]
    return v if v is not None else default


def ts(v: Any) -> str | None:
    """Unix timestamp (wrapped or not) -> ISO-8601 UTC, or None when unset/zero."""
    n = num(v)
    if not isinstance(n, (int, float)) or n <= 0:
        return None
    return datetime.fromtimestamp(n, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def hms(seconds: Any) -> str | None:
    """Seconds -> Slurm-style [D-]HH:MM:SS."""
    s = num(seconds)
    if s == UNLIMITED:
        return UNLIMITED
    if not isinstance(s, (int, float)) or s < 0:
        return None
    s = int(s)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{d}-{h:02d}:{m:02d}:{s:02d}" if d else f"{h:02d}:{m:02d}:{s:02d}"


def limit_minutes(v: Any) -> str | None:
    """Slurm time limits are in minutes."""
    n = num(v)
    if n == UNLIMITED:
        return UNLIMITED
    return hms(n * 60) if isinstance(n, (int, float)) else None


def mb(v: Any) -> str | None:
    """Megabytes -> human string (Slurm reports memory in MB)."""
    n = num(v)
    if n == UNLIMITED:
        return UNLIMITED
    if not isinstance(n, (int, float)):
        return None
    for unit, size in (("T", 1024 * 1024), ("G", 1024)):
        if n >= size:
            return f"{n / size:.1f}{unit}".replace(".0" + unit, unit)
    return f"{int(n)}M"


def size_bytes(n: Any) -> str | None:
    """Bytes -> human string (accounting reports MaxRSS etc. in bytes)."""
    n = num(n)
    if not isinstance(n, (int, float)) or n <= 0:
        return None
    for unit, size in (("T", 1 << 40), ("G", 1 << 30), ("M", 1 << 20), ("K", 1 << 10)):
        if n >= size:
            return f"{n / size:.1f}{unit}".replace(".0" + unit, unit)
    return f"{int(n)}B"


def exit_code(e: Any) -> str | None:
    """{"status":[...],"return_code":{...},"signal":{...}} -> "0:0" (code:signal) like sacct."""
    if not isinstance(e, dict):
        return None
    rc = num(e.get("return_code"), 0)
    sig = num((e.get("signal") or {}).get("id"), 0)
    return f"{rc}:{sig}"


def state(v: Any) -> str:
    """Job/node state lists -> "RUNNING" or "IDLE+DRAIN"."""
    if isinstance(v, dict):  # slurmdb: {"current": [...], "reason": ...}
        v = v.get("current")
    if isinstance(v, list):
        return "+".join(v)
    return str(v or "")


def tres(s: str | None) -> dict[str, str]:
    """ "cpu=2,mem=4G,node=1" -> {"cpu": "2", "mem": "4G", "node": "1"}."""
    out: dict[str, str] = {}
    for part in (s or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def tres_list(items: list[dict] | None) -> dict[str, int]:
    """slurmdb [{"type":"cpu","name":"","count":2}, ...] -> {"cpu": 2, "gres/gpu": 4}."""
    out: dict[str, int] = {}
    for t in items or []:
        key = t["type"] + (f"/{t['name']}" if t.get("name") else "")
        out[key] = t.get("count", 0)
    return out


def prune(d: dict) -> dict:
    """Drop empty values so responses stay small."""
    return {k: v for k, v in d.items() if v not in (None, "", [], {}, "None")}


# ---------------------------------------------------------------- jobs (slurmctld)

def job_row(j: dict) -> dict:
    """One line per job, like squeue."""
    st = state(j.get("job_state"))
    row = {
        "job_id": j.get("job_id"),
        "array": _array_label(j),
        "name": j.get("name"),
        "user": j.get("user_name"),
        "account": j.get("account"),
        "partition": j.get("partition"),
        "qos": j.get("qos"),
        "state": st,
        "time_limit": limit_minutes(j.get("time_limit")),
        "nodes": num(j.get("node_count")),
        "cpus": num(j.get("cpus")),
    }
    if "PENDING" in st:
        row["reason"] = j.get("state_reason")
        row["submitted"] = ts(j.get("submit_time"))
    else:
        row["nodelist"] = j.get("nodes")
        start = num(j.get("start_time"))
        if isinstance(start, (int, float)) and start > 0 and "RUNNING" in st:
            row["elapsed"] = hms(time.time() - start)
    return prune(row)


def job_detail(j: dict) -> dict:
    """Curated `scontrol show job` equivalent."""
    st = state(j.get("job_state"))
    req = tres(j.get("tres_req_str"))
    d = {
        **job_row(j),
        "state_description": j.get("state_description"),
        "requested": req,
        "allocated": tres(j.get("tres_alloc_str")) if "PENDING" not in st else None,
        "cpus_per_task": num(j.get("cpus_per_task")),
        "tasks": num(j.get("tasks")),
        "memory_per_node": mb(j.get("memory_per_node")) if num(j.get("memory_per_node")) else None,
        "memory_per_cpu": mb(j.get("memory_per_cpu")) if num(j.get("memory_per_cpu")) else None,
        "constraints": j.get("features"),
        "gres": j.get("tres_per_node") or j.get("tres_per_job"),
        "dependency": j.get("dependency"),
        "reservation": j.get("resv_name"),
        "priority": num(j.get("priority")),
        "eligible_time": ts(j.get("eligible_time")),
        "start_time": ts(j.get("start_time")),
        "end_time": ts(j.get("end_time")),
        "exit_code": exit_code(j.get("exit_code")) if "PENDING" not in st and "RUNNING" not in st else None,
        "submit_line": j.get("submit_line"),
        "work_dir": j.get("current_working_directory"),
        "stdout": j.get("stdout_expanded") or j.get("standard_output"),
        "stderr": j.get("stderr_expanded") or j.get("standard_error"),
        "batch_host": j.get("batch_host"),
    }
    if "PENDING" in st:
        # For pending jobs these are the backfill scheduler's estimates (`squeue --start`).
        d["expected_start"] = d.pop("start_time", None)
        d.pop("end_time", None)
    elif "RUNNING" in st:
        d["expected_end"] = d.pop("end_time", None)
    return prune(d)


def _array_label(j: dict) -> str | None:
    task = num(j.get("array_task_id"))
    if isinstance(task, int):
        return f"{num(j.get('array_job_id'))}_{task}"
    if j.get("array_task_string"):
        return f"{num(j.get('array_job_id'))}_[{j['array_task_string']}]"
    return None


# ---------------------------------------------------------------- jobs (slurmdbd / sacct)

def acct_row(j: dict) -> dict:
    t = j.get("time") or {}
    alloc = tres_list((j.get("tres") or {}).get("allocated"))
    return prune({
        "job_id": j.get("job_id"),
        "name": j.get("name"),
        "user": j.get("user"),
        "account": j.get("account"),
        "partition": j.get("partition"),
        "qos": j.get("qos"),
        "state": state(j.get("state")),
        "reason": (j.get("state") or {}).get("reason"),
        "exit_code": exit_code(j.get("exit_code")),
        "submitted": ts(t.get("submission")),
        "started": ts(t.get("start")),
        "ended": ts(t.get("end")),
        "elapsed": hms(t.get("elapsed")),
        "time_limit": limit_minutes(t.get("limit")),
        "nodes": j.get("nodes"),
        "alloc": {k: v for k, v in alloc.items() if k in ("cpu", "mem", "node", "billing") or k.startswith("gres/")},
    })


def acct_detail(j: dict) -> dict:
    d = acct_row(j)
    d.update(prune({
        "submit_line": j.get("submit_line"),
        "work_dir": j.get("working_directory"),
        "stdout": j.get("stdout_expanded") or j.get("stdout"),
        "stderr": j.get("stderr_expanded") or j.get("stderr"),
        "constraints": j.get("constraints"),
        "derived_exit_code": exit_code(j.get("derived_exit_code")),
        "requested": tres_list((j.get("tres") or {}).get("requested")),
        "steps": [step_row(s) for s in j.get("steps") or []],
    }))
    d["efficiency"] = efficiency(j)
    return d


def step_row(s: dict) -> dict:
    t = s.get("time") or {}
    usage_max = tres_list(((s.get("tres") or {}).get("requested") or {}).get("max"))
    return prune({
        "step": (s.get("step") or {}).get("id"),
        "name": (s.get("step") or {}).get("name"),
        "state": state(s.get("state")),
        "exit_code": exit_code(s.get("exit_code")),
        "elapsed": hms(t.get("elapsed")),
        "max_rss": size_bytes(usage_max.get("mem")),
        "nodes": (s.get("nodes") or {}).get("range"),
    })


def efficiency(j: dict) -> dict:
    """`seff`-style CPU and memory efficiency from accounting data.

    CPU efficiency = (user+system CPU time) / (elapsed * allocated CPUs).
    Memory efficiency = largest step MaxRSS / memory allocated per node.
    Both are approximations, exactly like seff's.
    """
    t = j.get("time") or {}
    alloc = tres_list((j.get("tres") or {}).get("allocated"))
    elapsed = num(t.get("elapsed"), 0) or 0
    cpus = alloc.get("cpu", 0)
    tot = t.get("total") or {}
    cpu_used = (tot.get("seconds", 0) or 0) + (tot.get("microseconds", 0) or 0) / 1e6
    max_rss = 0
    for s in j.get("steps") or []:
        m = tres_list(((s.get("tres") or {}).get("requested") or {}).get("max")).get("mem", 0)
        max_rss = max(max_rss, m)
    nodes = alloc.get("node", 1) or 1
    mem_alloc_per_node_mb = alloc.get("mem", 0) / nodes
    out = {
        "cpu_time_used": hms(cpu_used),
        "cpu_time_available": hms(elapsed * cpus),
        "cpu_efficiency_pct": round(100 * cpu_used / (elapsed * cpus), 1) if elapsed and cpus else None,
        "max_rss": size_bytes(max_rss),
        "memory_allocated_per_node": mb(mem_alloc_per_node_mb) if mem_alloc_per_node_mb else None,
        "memory_efficiency_pct": round(100 * (max_rss / 1024 / 1024) / mem_alloc_per_node_mb, 1)
        if max_rss and mem_alloc_per_node_mb else None,
    }
    if elapsed < 60:
        out["note"] = "Job ran under a minute; efficiency numbers are not meaningful."
    return prune(out)


# ---------------------------------------------------------------- nodes / partitions

def node_row(n: dict) -> dict:
    tr = tres(n.get("tres"))
    return prune({
        "name": n.get("name"),
        "state": state(n.get("state")),
        "partitions": n.get("partitions"),
        "features": n.get("active_features") or n.get("features"),
        "cpus": tr.get("cpu", n.get("cpus")),  # tres excludes specialized cores
        "cpus_alloc": n.get("alloc_cpus"),
        "load": round(n["cpu_load"] / 100, 2) if isinstance(n.get("cpu_load"), int) else None,
        # real_memory minus MemSpecLimit (memory reserved for slurmd/OS) is what jobs can get
        "memory": mb((n.get("real_memory") or 0) - (n.get("specialized_memory") or 0)),
        "memory_alloc": mb(n.get("alloc_memory")) if n.get("alloc_memory") else None,
        "gres": n.get("gres"),
        "gres_used": n.get("gres_used"),
        "reason": n.get("reason"),
        "reason_by": n.get("reason_set_by_user"),
        "reason_since": ts(n.get("reason_changed_at")),
    })


def node_detail(n: dict) -> dict:
    return {**node_row(n), **prune({
        "hardware": prune({
            "sockets": n.get("sockets"), "cores_per_socket": n.get("cores"),
            "threads_per_core": n.get("threads"), "cpus_total": n.get("cpus"),
            "real_memory": mb(n.get("real_memory")), "architecture": n.get("architecture"),
            "os": n.get("operating_system"),
        }),
        "specialized_cores": n.get("specialized_cores"),
        "specialized_memory": mb(n.get("specialized_memory")),
        "free_memory": mb(n.get("free_mem")),
        "tres": n.get("tres"),
        "tres_used": n.get("tres_used"),
        "slurmd_version": n.get("version"),
        "boot_time": ts(n.get("boot_time")),
        "slurmd_start_time": ts(n.get("slurmd_start_time")),
        "last_busy": ts(n.get("last_busy")),
        "address": n.get("address"),
        "comment": n.get("comment"),
    })}


def partition_row(p: dict) -> dict:
    mx, df = p.get("maximums") or {}, p.get("defaults") or {}
    return prune({
        "name": p.get("name"),
        "state": state((p.get("partition") or {}).get("state")),
        "default": "DEFAULT" in (p.get("flags") or []),
        "nodes": (p.get("nodes") or {}).get("configured"),
        "total_nodes": (p.get("nodes") or {}).get("total"),
        "total_cpus": (p.get("cpus") or {}).get("total"),
        "max_time": limit_minutes(mx.get("time")),
        "default_time": limit_minutes(df.get("time")),
        "max_nodes_per_job": num(mx.get("nodes")),
        "qos": (p.get("qos") or {}).get("assigned"),
        "allowed_qos": (p.get("qos") or {}).get("allowed"),
        "allowed_accounts": (p.get("accounts") or {}).get("allowed"),
        "tres": (p.get("tres") or {}).get("configured"),
        "priority_tier": (p.get("priority") or {}).get("tier"),
        "preempt_mode": p.get("preempt_mode"),
    })


def summarize_counts(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for s in items:
        out[s] = out.get(s, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))
