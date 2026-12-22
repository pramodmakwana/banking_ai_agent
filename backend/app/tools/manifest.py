"""The reviewed list of tools an agent may see (AX-2, SEC-4).

A model follows a tool's description, so a quiet change to one can redirect an agent
("tool poisoning"). ``manifest.json`` stores each tool's permissions and a hash of its
description and input schema. A test and the MCP server's start both compare it with the
code, so every change to a tool shows up as a manifest diff that a person reviews.

    uv run python -m app.tools.manifest --write     # after a reviewed change
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from app.tools.registry import TOOLS

MANIFEST = Path(__file__).with_name("manifest.json")


def current() -> dict[str, dict[str, Any]]:
    return {
        t.name: {
            "kind": t.kind,
            "risk": t.risk,
            "execute_roles": sorted(t.execute_roles),
            "definition_sha256": hashlib.sha256(
                json.dumps([t.description, t.json_schema()], sort_keys=True).encode()
            ).hexdigest(),
        }
        for t in TOOLS.values()
    }


def check_manifest() -> list[str]:
    """Names of tools that were added, removed or changed since the last review."""
    reviewed, now = json.loads(MANIFEST.read_text()), current()
    return sorted(n for n in reviewed.keys() | now.keys() if reviewed.get(n) != now.get(n))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    if parser.parse_args().write:
        MANIFEST.write_text(json.dumps(current(), indent=2, sort_keys=True) + "\n")
    print("changed:", ", ".join(check_manifest()) or "none")


if __name__ == "__main__":
    main()
