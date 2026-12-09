"""Plain-language explanations of Slurm job pending reasons (squeue's REASON column).

Source of truth for the codes: `man squeue`, section "JOB REASON CODES", and
https://slurm.schedmd.com/job_reason_codes.html . Explanations are written for
users; `action` says what usually helps.
"""

from __future__ import annotations

REASONS: dict[str, tuple[str, str]] = {
    "Priority": (
        "Other jobs with higher priority are queued ahead of this one for the same resources.",
        "Wait. Shorter time limits make a job a better backfill candidate.",
    ),
    "Resources": (
        "The job is next in line but the resources it asked for are not free yet.",
        "Wait; check expected start time. Asking for fewer nodes/CPUs/memory or less time can help.",
    ),
    "Dependency": (
        "The job waits for a dependency (--dependency) that is not yet satisfied.",
        "Check the jobs it depends on.",
    ),
    "DependencyNeverSatisfied": (
        "A job this one depends on ended in a way that can never satisfy the dependency (e.g. afterok on a failed job).",
        "Cancel it, or resubmit with a different dependency type.",
    ),
    "BeginTime": ("The job asked not to start before a given time (--begin).", "Wait, or update/clear the begin time."),
    "JobHeldUser": ("The user put the job on hold.", "Release it: scontrol release <jobid>."),
    "JobHeldAdmin": ("An administrator put the job on hold.", "Ask the administrators."),
    "PartitionDown": ("The partition is DOWN.", "Wait for admins, or submit to another partition."),
    "PartitionInactive": ("The partition is INACTIVE (not accepting or starting jobs).", "Use another partition."),
    "PartitionTimeLimit": (
        "The requested time limit exceeds the partition's MaxTime; the job will never start there.",
        "Lower --time (scontrol update jobid=<id> TimeLimit=...) or use another partition.",
    ),
    "PartitionNodeLimit": (
        "The requested node count is outside the partition's MinNodes/MaxNodes.",
        "Change --nodes or the partition.",
    ),
    "ReqNodeNotAvail": (
        "Nodes the job needs are unavailable: DOWN, DRAINED, or reserved (e.g. for maintenance).",
        "Check node states and reservations; a maintenance reservation often explains it.",
    ),
    "NodeDown": ("A node required by the job is DOWN.", "Wait for admins, or remove the node requirement."),
    "BadConstraints": (
        "The job's constraints (--constraint/-C, features) cannot be satisfied by any node.",
        "Check valid node features (slurm_nodes_search) and fix -C.",
    ),
    "InvalidAccount": ("The job's account is invalid.", "Resubmit with a valid --account."),
    "InvalidQOS": ("The job's QOS is invalid or not allowed for this user/account.", "Resubmit with a valid --qos."),
    "QOSNotAllowed": ("The QOS is not allowed in this partition or for this association.", "Pick another QOS."),
    "AccountNotAllowed": ("The account may not use this partition.", "Pick another partition/account."),
    "Reservation": ("The job waits for its advanced reservation to become active.", "Wait for the reservation start."),
    "Licenses": ("Requested licenses are not available.", "Wait."),
    "Cleaning": ("The job is being requeued and still cleaning up its previous run.", "Wait."),
    "Prolog": ("The job's PrologSlurmctld is running.", "Wait."),
    "SystemFailure": ("A Slurm, file system or network failure affects the job.", "Ask the administrators."),
    "JobLaunchFailure": ("The job could not be launched (e.g. file system or executable problem).", "Check paths; ask admins."),
    "NonZeroExitCode": ("The job ended with a non-zero exit code.", "Check its output files."),
    "TimeLimit": ("The job hit its time limit.", "Resubmit with a longer --time if allowed."),
    "OutOfMemory": ("The job ran out of memory.", "Request more memory (--mem / --mem-per-cpu)."),
    "None": ("No reason: the job is running or about to be evaluated by the scheduler.", ""),
}

# Prefix families: QOS*/Assoc* limits share a structure:
#   QOS|Assoc  [Grp|Max] <TRES> [PerUser|PerAccount|PerJob|PerNode|Mins|RunMins]  Limit
_LIMIT_FAMILIES = {
    "QOSGrp": "a group limit on the job's QOS (shared by everyone using that QOS)",
    "QOSMax": "a per-user/per-account/per-job maximum on the job's QOS",
    "AssocGrp": "a group limit on the job's association (its account, or a parent account)",
    "AssocMax": "a maximum on the job's association (user/account)",
    "QOS": "a limit on the job's QOS",
    "Assoc": "a limit on the job's association",
}


def explain(reason: str | None) -> dict | None:
    """Return {"reason", "meaning", "action"} for a Slurm reason code, or None if unset."""
    if not reason or reason == "None":
        return None
    # squeue may show compound reasons, e.g. "ReqNodeNotAvail, Reserved for maintenance"
    head = reason.split(",")[0].split("(")[0].strip()
    if head in REASONS:
        meaning, action = REASONS[head]
        return {"reason": reason, "meaning": meaning, "action": action}
    for prefix in sorted(_LIMIT_FAMILIES, key=len, reverse=True):
        if head.startswith(prefix) and head.endswith("Limit"):
            what = head[len(prefix):-len("Limit")]
            if what.endswith("PerJob") or what.startswith("MinTRES"):
                # A limit on the job itself: other jobs finishing will not help.
                return {
                    "reason": reason,
                    "meaning": f"The job's own request breaks {_LIMIT_FAMILIES[prefix]} ({what}). "
                    "It will not start as submitted.",
                    "action": "Cancel and resubmit within the limit (or `scontrol update` it while pending), "
                    "or use a QOS/account that allows it. slurm_limits_get shows the configured limits.",
                }
            return {
                "reason": reason,
                "meaning": f"The job would exceed {_LIMIT_FAMILIES[prefix]} ({what}). "
                "It starts when usage under that limit drops.",
                "action": "Wait for your (or your group's) other jobs to finish. "
                "slurm_limits_get shows the configured limits.",
            }
    return {"reason": reason, "meaning": "Not in the built-in table; see `man squeue` JOB REASON CODES.", "action": ""}
