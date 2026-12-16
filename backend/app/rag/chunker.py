"""Split policy Markdown into section chunks with citation metadata (RAG-1)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

_FRONTMATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_SECTION_NO = re.compile(r"^(\d+(?:\.\d+)*)\s+")


@dataclass
class PolicyMeta:
    policy_id: str
    title: str
    version: str
    effective_date: date | None
    source_path: str
    sha256: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Chunk:
    policy_id: str
    version: str
    section: str | None
    heading_path: str
    text: str

    @property
    def chunk_id(self) -> str:
        return f"{self.policy_id}@v{self.version}#{self.section or 'intro'}"

    @property
    def citation(self) -> str:
        """Stable, version-free key used by the agent and golden cases: KYC-001#3.2."""
        return f"{self.policy_id}#{self.section or 'intro'}"


def parse_policy(path: Path) -> tuple[PolicyMeta, list[Chunk]]:
    raw = path.read_text(encoding="utf-8")
    match = _FRONTMATTER.match(raw)
    if not match:
        raise ValueError(f"{path}: missing YAML front matter")
    front = yaml.safe_load(match.group(1))
    body = raw[match.end() :]
    meta = PolicyMeta(
        policy_id=str(front["policy_id"]),
        title=str(front["title"]),
        version=str(front["version"]),
        effective_date=front.get("effective_date"),
        source_path=str(path),
        sha256=hashlib.sha256(raw.encode()).hexdigest(),
        extra={k: v for k, v in front.items() if k not in {"policy_id", "title", "version"}},
    )
    return meta, chunk_markdown(body, meta)


def chunk_markdown(body: str, meta: PolicyMeta) -> list[Chunk]:
    """One chunk per heading that has body text, keeping the full heading path."""
    stack: list[tuple[int, str]] = []
    chunks: list[Chunk] = []
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        buffer.clear()
        if not text or not stack:
            return
        _, heading = stack[-1]
        section_match = _SECTION_NO.match(heading)
        path = " > ".join(h for lvl, h in stack if lvl > 1) or heading
        chunks.append(
            Chunk(
                policy_id=meta.policy_id,
                version=meta.version,
                section=section_match.group(1) if section_match else None,
                heading_path=f"{meta.title} > {path}",
                text=text,
            )
        )

    for line in body.splitlines():
        heading = _HEADING.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading.group(2).strip()))
        else:
            buffer.append(line)
    flush()
    return chunks
