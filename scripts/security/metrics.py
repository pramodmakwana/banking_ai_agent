#!/usr/bin/env python3
"""Delivery and gate metrics from GitHub, as Markdown. Needs the `gh` command, signed in.

    python3 scripts/security/metrics.py --days 30

Every number comes from pull requests and workflow runs, so nobody has to report anything.
How to read them: docs/security/developer-playbook.md.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

GATES = ("CI", "Security", "Kubernetes", "DAST", "Release")


def api(path: str, key: str | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in range(1, 11):
        url = f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}&per_page=100&page={page}"
        done = subprocess.run(["gh", "api", url], capture_output=True, check=True)
        data = json.loads(done.stdout)
        batch = data[key] if key else data
        items += batch
        if len(batch) < 100:
            break
    return items


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def minutes(start: str, end: str) -> float:
    return (when(end) - when(start)).total_seconds() / 60


def show(value: float) -> str:
    return f"{value:.0f} min" if value < 120 else f"{value / 60:.1f} h"


def median(values: list[float]) -> str:
    return show(statistics.median(values)) if values else "no data"


def share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "no data"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    days = parser.parse_args().days
    since = datetime.now(UTC) - timedelta(days=days)

    merged = [
        p
        for p in api("pulls?state=closed&sort=updated&direction=desc")
        if p["merged_at"] and when(p["merged_at"]) > since
    ]
    red_merges, waits = [], []
    for pr in merged:
        checks = api(f"commits/{pr['head']['sha']}/check-runs?filter=latest", "check_runs")
        done = [c for c in checks if c["completed_at"]]
        if any(
            c["conclusion"] == "failure" or when(c["completed_at"]) > when(pr["merged_at"])
            for c in done
        ):
            red_merges.append(f"#{pr['number']}")
        if done:
            first, last = (f(c[k] for c in done) for f, k in ((min, "started_at"), (max, "completed_at")))
            waits.append(minutes(first, last))

    runs = [
        r
        for r in api(f"actions/runs?created=%3E{since:%Y-%m-%d}", "workflow_runs")
        if r["conclusion"] in ("success", "failure") and r["name"] in (*GATES, "Deploy")
    ]
    by_name = defaultdict(list)
    commits = defaultdict(dict)
    for r in runs:
        by_name[r["name"]].append(r)
        if r["event"] == "push" and r["head_branch"] == "main":
            commits[r["head_sha"]][r["name"]] = r

    # A commit on main is healthy when none of its gates failed.
    states = sorted(
        (max(r["updated_at"] for r in c.values()), all(r["conclusion"] == "success" for r in c.values()))
        for c in commits.values()
    )
    broken_since, repairs = None, []
    for finished, healthy in states:
        if not healthy:
            broken_since = broken_since or finished
        elif broken_since:
            repairs.append(minutes(broken_since, finished))
            broken_since = None

    deploys = [r for r in by_name["Deploy"] if r["conclusion"] == "success"]
    print(f"## Pipeline metrics, last {days} days\n")
    print("| Metric | Value |\n|---|---|")
    print(f"| Pull requests merged | {len(merged)} |")
    print(f"| Median time from opening to merge | {median([minutes(p['created_at'], p['merged_at']) for p in merged])} |")
    print(f"| Median wait for all checks | {median(waits)} |")
    print(f"| Merged before every check was green | {share(len(red_merges), len(merged))} {' '.join(red_merges)} |")
    print(f"| Commits on main with every gate green | {share(sum(h for _, h in states), len(states))} |")
    print(f"| Median time to repair a red main | {median(repairs)} |")
    print(f"| Deployments | {len(deploys)} |")
    print("\n| Workflow | Runs | Passed | Median time |\n|---|---|---|---|")
    for name in (*GATES, "Deploy"):
        rs = by_name[name]
        passed = [r for r in rs if r["conclusion"] == "success"]
        time = median([minutes(r["run_started_at"], r["updated_at"]) for r in passed])
        print(f"| {name} | {len(rs)} | {share(len(passed), len(rs))} | {time} |")


if __name__ == "__main__":
    main()
