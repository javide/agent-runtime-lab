"""Enforce owner-only, manual GitHub Actions workflows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIRECTORY = ROOT / ".github" / "workflows"
ALLOWED_EVENTS = {"workflow_dispatch"}
REQUIRED_GUARDS = {
    "github.actor == github.repository_owner",
    "github.triggering_actor == github.repository_owner",
}


def workflow_events(document: dict[str, Any]) -> set[str]:
    configured = document.get("on")
    if isinstance(configured, str):
        return {configured}
    if isinstance(configured, dict):
        return set(configured)
    return set()


def main() -> None:
    findings: list[str] = []
    workflow_paths = sorted((*WORKFLOW_DIRECTORY.glob("*.yml"), *WORKFLOW_DIRECTORY.glob("*.yaml")))
    if not workflow_paths:
        raise SystemExit("Workflow security check failed: no workflow files found")

    for path in workflow_paths:
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        relative = path.relative_to(ROOT)
        if not isinstance(document, dict):
            findings.append(f"{relative}: workflow is not a YAML mapping")
            continue

        events = workflow_events(document)
        if events != ALLOWED_EVENTS:
            findings.append(
                f"{relative}: allowed trigger is only workflow_dispatch; found {sorted(events)}"
            )

        jobs = document.get("jobs")
        if not isinstance(jobs, dict) or not jobs:
            findings.append(f"{relative}: no jobs found")
            continue
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                findings.append(f"{relative}: job {job_name} is not a mapping")
                continue
            condition = str(job.get("if", ""))
            missing = sorted(guard for guard in REQUIRED_GUARDS if guard not in condition)
            if missing:
                findings.append(f"{relative}: job {job_name} is missing owner guards: {missing}")

    if findings:
        raise SystemExit("Workflow security check failed:\n" + "\n".join(findings))
    print("Workflow security check passed: manual dispatch and owner guards only.")


if __name__ == "__main__":
    main()
