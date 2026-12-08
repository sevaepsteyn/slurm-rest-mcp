"""Site profiles: local conventions layered over generic Slurm.

Generic checks use the live cluster (partitions, node features). A site profile adds policy
that slurmrestd cannot tell us, e.g. "NERSC rejects jobs without -C". Keep facts sourced and dated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class QOS:
    name: str
    max_hours: float | None
    max_nodes: float | None = None
    note: str = ""


@dataclass(frozen=True)
class SiteProfile:
    name: str
    instructions: str = ""
    docs: dict[str, str] = field(default_factory=dict)
    required_constraint: tuple[str, ...] = ()
    recommend_account: bool = False
    default_qos: str | None = None
    qos: tuple[QOS, ...] = ()
    batch_only_qos_excluded: tuple[str, ...] = ()

    def check(self, req: dict) -> list[str]:
        """Static policy checks on a draft job request. Returns warnings."""
        return []


GENERIC = SiteProfile(name="generic")


class _Nersc(SiteProfile):
    def check(self, req: dict) -> list[str]:
        w: list[str] = []
        c = req.get("constraint")
        if not c:
            w.append(
                "NERSC: -C/--constraint is required (cpu, gpu, gpu&hbm40g or gpu&hbm80g); without it sbatch fails "
                "with 'No architecture specified, cannot estimate job costs.'"
            )
        elif c not in self.required_constraint:
            w.append(f"NERSC: constraint {c!r} is not one of {', '.join(self.required_constraint)}.")
        if not req.get("account"):
            w.append(
                "NERSC: set -A/--account <project>. Without it you may get 'Job request does not match any "
                "supported policy'; with an Iris default the default project is charged."
            )
        qname = req.get("qos") or self.default_qos
        q = next((x for x in self.qos if x.name == qname), None)
        hours = req.get("time_minutes", 0) / 60 if req.get("time_minutes") else None
        if req.get("qos") and q is None:
            w.append(f"NERSC: QOS {qname!r} is not in the documented list ({', '.join(x.name for x in self.qos)}).")
        if q:
            if q.name in self.batch_only_qos_excluded:
                w.append(f"NERSC: QOS {q.name} does not accept sbatch; use salloc.")
            if hours and q.max_hours and hours > q.max_hours:
                w.append(f"NERSC: QOS {q.name} allows at most {q.max_hours} h; requested {hours:g} h.")
            if q.max_nodes and q.max_nodes >= 1 and (req.get("nodes") or 1) > q.max_nodes:
                w.append(f"NERSC: QOS {q.name} allows at most {int(q.max_nodes)} nodes.")
            if q.name == "preempt" and hours is not None and hours < 2:
                w.append("NERSC: preempt jobs are charged a 2-hour minimum walltime.")
            if not req.get("qos"):
                w.append(f"NERSC: no --qos given, so the default QOS ({self.default_qos}: max 30 min) applies.")
        tpn = req.get("ntasks_per_node")
        if c and tpn:
            per_node_cores = 128 if c == "cpu" else 64
            want = 2 * math.floor(per_node_cores / tpn) if tpn <= per_node_cores else None
            if want and req.get("cpus_per_task") != want:
                w.append(
                    f"NERSC: with {tpn} tasks/node on {c.split('&')[0]} nodes the docs recommend "
                    f"-c {want} (2 x floor({per_node_cores}/{tpn})) plus --cpu-bind=cores."
                )
        if c and c.startswith("gpu") and not req.get("gpus_per_node"):
            w.append("NERSC: GPU jobs must request GPUs explicitly (e.g. --gpus-per-node=4); otherwise "
                     "'no CUDA-capable device is detected'.")
        return w


# Facts from docs.nersc.gov, retrieved 2026-12-08. Policies change: verify before relying on them.
NERSC = _Nersc(
    name="nersc",
    instructions=(
        "Site: NERSC (Perlmutter). Jobs need -C cpu|gpu (gpu&hbm40g / gpu&hbm80g) and should set -A <project>. "
        "Default QOS is debug (30 min, 8 nodes). Programmatic access at NERSC is via the Superfacility API, "
        "not slurmrestd. Policies: https://docs.nersc.gov/jobs/policy/"
    ),
    docs={
        "policy": "https://docs.nersc.gov/jobs/policy/",
        "running_jobs": "https://docs.nersc.gov/systems/perlmutter/running-jobs/",
        "troubleshooting": "https://docs.nersc.gov/jobs/troubleshooting/",
        "jobscript_generator": "https://docs.nersc.gov/jobs/jobscript-generator/",
        "sfapi": "https://docs.nersc.gov/services/sfapi/",
    },
    required_constraint=("cpu", "gpu", "gpu&hbm40g", "gpu&hbm80g"),
    recommend_account=True,
    default_qos="debug",
    qos=(
        QOS("regular", 48, None, "exclusive nodes"),
        QOS("debug", 0.5, 8, "default QOS; run limit 2, submit limit 5"),
        QOS("shared", 48, 0.5, "fraction of a node; charged for the fraction"),
        QOS("interactive", 4, 4, "salloc only; run/submit limit 2"),
        QOS("shared_interactive", 4, 0.5, "salloc, fraction of a node"),
        QOS("premium", 48, None, "charge factor 2-4; submit limit 5"),
        QOS("preempt", 48, 128, "preemptible after 2 h; 2 h minimum charge; use --requeue"),
        QOS("debug_preempt", 0.5, 2, "preemptible after 5 min"),
        QOS("overrun", 48, None, "free; only for projects out of allocation; preemptible after 2 h"),
        QOS("shared_overrun", 48, 0.5, "free; fraction of a node"),
    ),
    batch_only_qos_excluded=("interactive", "shared_interactive"),
)

PROFILES = {p.name: p for p in (GENERIC, NERSC)}


def get_profile(name: str) -> SiteProfile:
    try:
        return PROFILES[name]
    except KeyError:
        raise SystemExit(f"Unknown SLURM_MCP_SITE {name!r}; choose one of {', '.join(PROFILES)}") from None
