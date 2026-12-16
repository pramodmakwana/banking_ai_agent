"""MCP server exposing the same tools as the REST mock systems (AX-2).

Every tool runs through ``ToolExecutor`` as the agent identity, so the same rules
hold over MCP: reads run, writes become proposals that a human must approve, and
inputs are validated before anything executes.

    uv run python -m app.mcp_server            # stdio, for MCP clients
    uv run python -m app.mcp_server --http     # streamable HTTP on :8001/mcp
"""

from __future__ import annotations

import argparse
import inspect
from typing import Any

from mcp.server.mcpserver import MCPServer
from pydantic import Field
from sqlalchemy import select

from app.db.models import Case
from app.db.session import get_sessionmaker
from app.tools.base import Actor, Tool
from app.tools.executor import ToolExecutor
from app.tools.registry import TOOLS


def _make_handler(tool: Tool) -> Any:
    fields = tool.input_model.model_fields

    def handler(**kwargs: Any) -> dict[str, Any]:
        case_reference = kwargs.pop("case_reference", None)
        with get_sessionmaker()() as db:
            case = (
                db.scalar(select(Case).where(Case.reference == case_reference))
                if case_reference
                else None
            )
            result = ToolExecutor(db).execute(
                tool.name,
                {k: v for k, v in kwargs.items() if v is not None},
                Actor.agent(),
                case=case,
            )
            db.commit()
            return result.model_dump(mode="json", exclude_none=True)

    params = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            annotation=info.annotation,
            default=Field(
                default=info.default if not info.is_required() else ...,
                description=info.description,
            ),
        )
        for name, info in fields.items()
    ]
    params.append(
        inspect.Parameter(
            "case_reference",
            inspect.Parameter.KEYWORD_ONLY,
            annotation=str | None,
            default=Field(default=None, description="Case reference, e.g. ONB-2026-0001"),
        )
    )
    handler.__signature__ = inspect.Signature(params, return_annotation=dict[str, Any])  # type: ignore[attr-defined]
    handler.__annotations__ = {p.name: p.annotation for p in params} | {"return": dict[str, Any]}
    handler.__name__ = tool.llm_name
    return handler


def build_server() -> MCPServer:
    server = MCPServer(
        name="northbridge-onboarding-tools",
        instructions=(
            "Tools for investigating bank onboarding cases. Read tools return data. "
            "Write tools never execute directly: they create a proposed action that a "
            "bank employee must approve."
        ),
    )
    for tool in TOOLS.values():
        server.add_tool(
            _make_handler(tool), name=tool.llm_name, description=f"[{tool.kind}] {tool.description}"
        )
    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true")
    args = parser.parse_args()
    server = build_server()
    if args.http:
        server.run("streamable-http", port=8001)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
