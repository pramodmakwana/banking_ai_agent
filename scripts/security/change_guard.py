#!/usr/bin/env python3
"""Checks a pull request for the ways AI-written code goes wrong (docs/security/ai-coding-policy.md).

1. Hidden characters: invisible or direction-changing Unicode can carry instructions to a
   coding assistant, or make code read differently from what it does.
2. New packages: assistants invent package names, and attackers register them. Every new name
   in a lock file must come from the public registry and be at least 30 days old.
3. Weaker gates: removed tests, silenced findings and edits to the gates themselves need a line
   "Gate change: <reason>" in the pull request description.
4. Declaration: the description says whether an assistant was used, and that a person read it.

Standard library only. Compares HEAD with its first parent, which is what a pull request
adds to its base branch when GitHub checks out the merge commit.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta

MIN_AGE = timedelta(days=30)
HIDDEN = re.compile(
    "[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff\U000e0000-\U000e007f]"
)
GATES = re.compile(
    r"^(\.github/(workflows|rulesets)/|\.github/CODEOWNERS$|\.claude/|\.semgrep/|\.zap/|policy/|scripts/security/"
    r"|k8s/admission/|\.trivyignore$|\.gitleaks\.toml$|evals/thresholds\.yaml$|backend/app/tools/manifest\.json$)"
)
SILENCED = re.compile(
    r"#\s*(noqa|type:\s*ignore)|nosemgrep|checkov:skip|gitleaks:allow|zizmor:\s*ignore|eslint-disable"
    r"|@ts-(ignore|expect-error|nocheck)|pytest\.mark\.(skip|xfail)|pytest\.skip\("
)
TEST = re.compile(r"^\s*(async\s+)?def (test_\w+)")
PINNED_ACTION = re.compile(r"^\s*(-\s+)?uses:\s+\S+@[0-9a-f]{40}(\s+#.*)?$")


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, check=True)
    return done.stdout.decode("utf-8", errors="replace")


def changed_lines(diff: str) -> dict[str, tuple[list[str], list[str]]]:
    """Path -> (added lines, removed lines), from ``git diff -U0``."""
    files: dict[str, tuple[list[str], list[str]]] = {}
    old = path = ""
    in_hunk = False
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith("--- "):
            old = line[4:].removeprefix("a/")
        elif not in_hunk and line.startswith("+++ "):
            path = old if line[4:] == "/dev/null" else line[4:].removeprefix("b/")
            files[path] = ([], [])
        elif in_hunk and line[:1] in "+-" and line:
            files[path]["+-".index(line[0])].append(line[1:])
    return files


def hidden_characters(files: dict[str, tuple[list[str], list[str]]]) -> list[str]:
    found = []
    for path, (added, _) in files.items():
        for line in added:
            if match := HIDDEN.search(line):
                found.append(f"`{path}` adds the invisible character U+{ord(match.group()):04X}")
                break
    return found


def python_packages(lock: str) -> set[tuple[str, bool]]:
    """(name, comes from the public registry) for every package in uv.lock."""
    packages = tomllib.loads(lock).get("package", []) if lock else []
    return {
        (p["name"], p["source"].get("registry") == "https://pypi.org/simple")
        for p in packages
        if "virtual" not in p["source"]
    }


def node_packages(lock: str) -> set[tuple[str, bool]]:
    packages = json.loads(lock).get("packages", {}) if lock else {}
    return {
        (
            p.get("name") or path.rpartition("node_modules/")[2],
            p.get("inBundle", False)
            or p.get("resolved", "").startswith("https://registry.npmjs.org/"),
        )
        for path, p in packages.items()
        if path
    }


def first_release(ecosystem: str, name: str) -> datetime | None:
    """When the package first appeared, or None if the registry does not know it."""
    if ecosystem == "PyPI":
        url = f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json"
    else:
        url = f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if ecosystem == "PyPI":
        times = [f["upload_time_iso_8601"] for r in data["releases"].values() for f in r]
    else:
        times = [data["time"]["created"]]
    return min(datetime.fromisoformat(t) for t in times) if times else None


def new_packages(
    ecosystem: str, before: set[tuple[str, bool]], after: set[tuple[str, bool]]
) -> list[str]:
    found = []
    for name, from_registry in sorted(after - before):
        if not from_registry:
            found.append(f"{ecosystem} package `{name}` does not come from the public registry")
            continue
        released = first_release(ecosystem, name)
        if released is None:
            found.append(f"{ecosystem} package `{name}` does not exist in the registry")
        elif datetime.now(UTC) - released < MIN_AGE:
            found.append(f"{ecosystem} package `{name}` is new: first released {released:%Y-%m-%d}")
    return found


def weaker_gates(files: dict[str, tuple[list[str], list[str]]]) -> list[str]:
    found = []
    kept = {m.group(2) for added, _ in files.values() for x in added if (m := TEST.match(x))}
    for path, (added, removed) in files.items():
        # A new version of a pinned action is routine; Dependabot does it every week.
        if GATES.match(path) and not all(PINNED_ACTION.match(x) for x in added + removed):
            found.append(f"`{path}` is part of a gate")
        elif path.endswith((".py", ".ts", ".tsx", ".js", ".mjs", ".tf", ".yaml", ".yml")):
            before = sum(bool(SILENCED.search(x)) for x in removed)
            if sum(bool(SILENCED.search(x)) for x in added) > before:
                found.append(f"`{path}` silences a check")
        gone = {m.group(2) for x in removed if (m := TEST.match(x))} - kept
        found += [f"`{path}` removes `{name}`" for name in sorted(gone)]
    return found


def ticked(body: str, text: str) -> bool:
    return bool(re.search(rf"^\s*[-*] \[[xX]\] .*{re.escape(text)}", body, re.MULTILINE))


def declaration(body: str) -> list[str]:
    used, unused = ticked(body, "AI assistant wrote"), ticked(body, "No AI assistant")
    if used == unused:
        return ["tick one of the two lines under **AI assistance** in the description"]
    if used and not ticked(body, "I read every changed line"):
        return ["AI-written code needs the tick **I read every changed line**"]
    return []


def main() -> int:
    base = os.environ.get("GUARD_BASE", "HEAD^1")
    body = os.environ.get("PR_BODY", "")
    files = changed_lines(git("diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base, "HEAD"))

    def lock(ref: str, path: str) -> str:
        try:
            return git("show", f"{ref}:{path}") if path in files else ""
        except subprocess.CalledProcessError:
            return ""  # the file is new or deleted

    py, js = "backend/uv.lock", "frontend/package-lock.json"
    results = {
        "Hidden characters": hidden_characters(files),
        "New packages": new_packages("PyPI", python_packages(lock(base, py)), python_packages(lock("HEAD", py)))
        + new_packages("npm", node_packages(lock(base, js)), node_packages(lock("HEAD", js))),
    }
    gates = weaker_gates(files)
    reason = re.search(r"^Gate change:[ \t]*(\S.{9,})$", body.replace("\r", ""), re.MULTILINE)
    results["Weaker gates"] = [] if reason else gates
    if os.environ.get("PR_AUTHOR") != "dependabot[bot]":
        results["Declaration"] = declaration(body)

    report = ["## Change guard", ""]
    for name, problems in results.items():
        report.append(f"- **{name}:** {'stop' if problems else 'ok'}")
        report += [f"  - {p}" for p in problems]
    if gates and reason:
        report += ["", f"Gate change accepted with the reason: {reason.group(1).strip()}"]
        report += [f"- {g}" for g in gates]
    elif gates:
        report += ["", "If this is intended, add a line `Gate change: <reason>` to the description."]
    text = "\n".join(report) + "\n"
    print(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)
    return 1 if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
