"""Turn an sbatch script into a slurmrestd job description.

slurmrestd does NOT read #SBATCH directives (verified on 26.05: a script with
`#SBATCH --time=3 --qos=debug` ran with the partition defaults). `sbatch` parses them
client-side, so we must too. Unsupported directives are rejected, never silently dropped.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

from .fmt import hms

# directive -> (job_desc field, converter). Long names; short aliases below.
_LONG: dict[str, tuple[str, str]] = {
    "job-name": ("name", "str"),
    "account": ("account", "str"),
    "partition": ("partition", "str"),
    "qos": ("qos", "str"),
    "constraint": ("constraints", "str"),
    "nodes": ("nodes", "str"),
    "ntasks": ("tasks", "int"),
    "ntasks-per-node": ("tasks_per_node", "int"),
    "cpus-per-task": ("cpus_per_task", "int"),
    "time": ("time_limit", "time"),
    "mem": ("memory_per_node", "mem"),
    "mem-per-cpu": ("memory_per_cpu", "mem"),
    "gpus": ("tres_per_job", "gpu"),
    "gpus-per-node": ("tres_per_node", "gpu"),
    "gpus-per-task": ("tres_per_task", "gpu"),
    "gres": ("tres_per_node", "gres"),
    "array": ("array", "str"),
    "output": ("standard_output", "str"),
    "error": ("standard_error", "str"),
    "dependency": ("dependency", "str"),
    "reservation": ("reservation", "str"),
    "comment": ("comment", "str"),
    "chdir": ("current_working_directory", "str"),
    "requeue": ("requeue", "true"),
    "no-requeue": ("requeue", "false"),
}
_SHORT = {"J": "job-name", "A": "account", "p": "partition", "q": "qos", "C": "constraint", "N": "nodes",
          "n": "ntasks", "c": "cpus-per-task", "t": "time", "G": "gpus", "a": "array", "o": "output",
          "e": "error", "d": "dependency", "D": "chdir"}
_FLAGS = {"requeue", "no-requeue"}  # take no value

SUPPORTED = sorted(_LONG)


class ScriptError(ValueError):
    pass


@dataclass
class ParsedScript:
    job: dict = field(default_factory=dict)
    directives: list[str] = field(default_factory=list)

    @property
    def time_minutes(self) -> int | None:
        t = self.job.get("time_limit")
        return t["number"] if isinstance(t, dict) else None

    def summary(self) -> dict:
        j = self.job
        return {k: v for k, v in {
            "name": j.get("name"), "account": j.get("account") or "(your default)",
            "partition": j.get("partition") or "(default)", "qos": j.get("qos") or "(default)",
            "nodes": j.get("nodes") or "1", "tasks": j.get("tasks"), "tasks_per_node": j.get("tasks_per_node"),
            "cpus_per_task": j.get("cpus_per_task"),
            "time_limit": hms(self.time_minutes * 60) if self.time_minutes else "(partition default)",
            "memory_per_node": f"{j['memory_per_node']['number']}M" if "memory_per_node" in j else None,
            "memory_per_cpu": f"{j['memory_per_cpu']['number']}M" if "memory_per_cpu" in j else None,
            "gpus": j.get("tres_per_job") or j.get("tres_per_node") or j.get("tres_per_task"),
            "constraint": j.get("constraints"), "array": j.get("array"), "dependency": j.get("dependency"),
            "work_dir": j.get("current_working_directory"),
        }.items() if v is not None}


def parse_walltime(s: str) -> int:
    """Slurm time formats -> minutes: M, M:S, H:M:S, D-H, D-H:M, D-H:M:S (seconds round up)."""
    s = s.strip()
    try:
        if "-" in s:
            dpart, rest = s.split("-", 1)
            parts = [int(x) for x in rest.split(":")] + [0, 0]
            return int(dpart) * 1440 + parts[0] * 60 + parts[1] + (1 if parts[2] else 0)
        parts = [int(x) for x in s.split(":")]
        if len(parts) == 1:
            return parts[0]
        if len(parts) == 2:
            return parts[0] + (1 if parts[1] else 0)
        return parts[0] * 60 + parts[1] + (1 if parts[2] else 0)
    except (ValueError, IndexError):
        raise ScriptError(f"Cannot parse time {s!r}; use [D-]HH:MM:SS, MM:SS or minutes.") from None


def parse_mem_mb(s: str) -> int:
    m = re.fullmatch(r"(\d+)([KMGT]?)B?", s.strip().upper())
    if not m:
        raise ScriptError(f"Cannot parse memory {s!r}; use e.g. 4G, 500M or 4096 (MB).")
    n, unit = int(m.group(1)), m.group(2) or "M"
    return {"K": max(1, n // 1024), "M": n, "G": n * 1024, "T": n * 1024 * 1024}[unit]


def _convert(kind: str, value: str, name: str):
    if kind == "str":
        return value
    if kind == "int":
        if not value.isdigit():
            raise ScriptError(f"--{name} needs a whole number, got {value!r}.")
        return int(value)
    if kind == "time":
        return {"set": True, "infinite": False, "number": parse_walltime(value)}
    if kind == "mem":
        return {"set": True, "infinite": False, "number": parse_mem_mb(value)}
    if kind == "gpu":  # --gpus-per-node=4 or =a100:4
        return f"gres/gpu:{value}"
    if kind == "gres":  # --gres=gpu:2 -> gres/gpu:2
        return ",".join(p if p.startswith("gres/") else f"gres/{p}" for p in value.split(","))
    if kind == "true":
        return True
    if kind == "false":
        return False
    raise AssertionError(kind)


def parse(script: str) -> ParsedScript:
    """Parse #SBATCH lines like sbatch: they must come before the first command."""
    if not script.startswith("#!"):
        raise ScriptError("A batch script must start with a shebang line, e.g. #!/bin/bash.")
    out = ParsedScript()
    unsupported: list[str] = []
    for line in script.splitlines()[1:]:
        s = line.strip()
        if not s:
            continue
        if not s.startswith("#"):
            break  # first command: sbatch stops reading directives here
        if not s.startswith("#SBATCH"):
            continue
        try:
            tokens = shlex.split(s[len("#SBATCH"):], comments=True)
        except ValueError as e:
            raise ScriptError(f"Cannot parse {s!r}: {e}") from None
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("--"):
                name, eq, val = tok[2:].partition("=")
                if not eq and name not in _FLAGS:
                    i += 1
                    val = tokens[i] if i < len(tokens) else ""
            elif tok.startswith("-") and len(tok) >= 2:
                name = _SHORT.get(tok[1], f"-{tok[1]}")
                val = tok[2:].lstrip("=")
                if not val:
                    i += 1
                    val = tokens[i] if i < len(tokens) else ""
            else:
                raise ScriptError(f"Unexpected token {tok!r} in {s!r}.")
            i += 1
            if name not in _LONG:
                unsupported.append(name if name.startswith("-") else f"--{name}")
                continue
            if name not in _FLAGS and val == "":
                raise ScriptError(f"--{name} needs a value.")
            field_, kind = _LONG[name]
            out.job[field_] = _convert(kind, val, name)
            out.directives.append(f"--{name}" + ("" if name in _FLAGS else f"={val}"))
    if unsupported:
        raise ScriptError(
            f"Unsupported #SBATCH option(s): {', '.join(sorted(set(unsupported)))}. They would be ignored by "
            f"slurmrestd, so the job would not run as written. Supported: {', '.join('--' + s for s in SUPPORTED)}."
        )
    return out
