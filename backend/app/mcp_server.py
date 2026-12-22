"""MCP server exposing the same tools as the REST mock systems (AX-2).

Every tool runs through ``ToolExecutor`` as the agent identity, so the same rules
hold over MCP: reads run, writes become proposals that a human must approve, and
inputs are validated before anything executes.

    uv run python -m app.mcp_server            # stdio, for a client on this machine
    uv run python -m app.mcp_server --http     # streamable HTTP on 127.0.0.1:8001/mcp

Over HTTP every caller needs a bearer token (TM-08, SEC-4):

    uv run python -m app.mcp_server --issue-token analyst@northbridge.example --scopes tools:read

- A token belongs to one active user, lasts an hour, and works only here: session tokens
  are refused by this server and MCP tokens are refused by the API.
- ``tools:read`` allows the read tools. ``tools:propose`` also allows the write tools, which
  still only create proposals. Tools outside the scope are neither listed nor callable.
- Calls are limited per user and audited as ``mcp:<user id>``.
- The server will not start if a tool differs from the reviewed ``app/tools/manifest.json``.
"""

from __future__ import annotations

import argparse
import inspect
import time
import uuid
from collections import defaultdict, deque
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import Tool as MCPTool
from pydantic import AnyHttpUrl, Field
from sqlalchemy import select

from app.audit import service as audit
from app.core.config import get_settings
from app.core.security import InvalidToken, create_token, decode_token
from app.db.models import ActorType, Case, User
from app.db.session import get_sessionmaker
from app.tools.base import Actor, ActorKind, Tool
from app.tools.executor import ToolExecutor
from app.tools.manifest import check_manifest
from app.tools.registry import BY_LLM_NAME, TOOLS

AUDIENCE = "mcp"
READ, PROPOSE = "tools:read", "tools:propose"
SCOPES = (READ, PROPOSE)


class ToolAccessError(ToolError):
    """The caller may not make this call. The message goes back to the client."""


def issue_token(user: User, scopes: list[str], *, ttl_minutes: int = 60) -> str:
    if unknown := set(scopes) - set(SCOPES):
        raise ValueError(f"unknown scopes: {', '.join(sorted(unknown))}")
    claims = {"sub": str(user.id), "aud": AUDIENCE, "scopes": scopes}
    return create_token(claims, ttl_minutes=ttl_minutes)


class UserTokenVerifier:
    """Accepts tokens from ``issue_token`` whose user is still active."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = decode_token(token)
        except InvalidToken:
            return None
        if claims.get("aud") != AUDIENCE:
            return None
        with get_sessionmaker()() as db:
            user = db.get(User, uuid.UUID(claims["sub"]))
            if user is None or not user.is_active:
                return None
        return AccessToken(
            token=token,
            client_id=claims["sub"],
            subject=claims["sub"],
            scopes=claims["scopes"],
            expires_at=claims["exp"],
            resource=get_settings().mcp_url,
        )


class RateLimiter:
    """At most ``limit`` calls per user in a sliding minute, in this process."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.calls: defaultdict[str, deque[float]] = defaultdict(deque)

    def check(self, user_id: str) -> None:
        now = time.monotonic()
        recent = self.calls[user_id]
        while recent and recent[0] <= now - 60:
            recent.popleft()
        if len(recent) >= self.limit:
            raise ToolAccessError("too many tool calls, try again in a minute")
        recent.append(now)


def _allowed(tool: Tool, scopes: list[str]) -> bool:
    return (READ if tool.kind == "read" else PROPOSE) in scopes


class ToolServer(MCPServer):
    """Over HTTP, shows a caller only the tools that its token may use."""

    http_auth = False

    async def list_tools(self) -> list[MCPTool]:
        tools = await super().list_tools()
        if not self.http_auth:
            return tools
        token = get_access_token()
        scopes = token.scopes if token else []
        return [t for t in tools if _allowed(BY_LLM_NAME[t.name], scopes)]


def _make_handler(tool: Tool, limiter: RateLimiter | None) -> Any:
    """``limiter`` is set over HTTP, where every call must carry a token."""
    fields = tool.input_model.model_fields

    def authorize() -> Actor:
        if limiter is None:
            return Actor.agent()
        token = get_access_token()
        if token is None or token.subject is None:
            raise ToolAccessError("sign in required")
        actor = Actor(ActorKind.AGENT, f"mcp:{token.subject}", "agent")
        limiter.check(token.subject)
        if not _allowed(tool, token.scopes):
            with get_sessionmaker()() as db:
                audit.record(
                    db,
                    event_type="tool.denied",
                    actor_type=ActorType.AGENT,
                    actor_id=actor.id,
                    payload={"tool": tool.name, "scopes": token.scopes},
                )
                db.commit()
            raise ToolAccessError(f"this token may not use {tool.name}")
        return actor

    def handler(**kwargs: Any) -> dict[str, Any]:
        actor = authorize()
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
                actor,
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


def build_server(*, http: bool = False) -> ToolServer:
    s = get_settings()
    auth: dict[str, Any] = {}
    if http:
        url = AnyHttpUrl(s.mcp_url)
        auth = {
            "token_verifier": UserTokenVerifier(),
            "auth": AuthSettings(
                issuer_url=url,
                resource_server_url=url,
                validate_token_resource=True,
                required_scopes=[READ],
            ),
        }
    server = ToolServer(
        name="northbridge-onboarding-tools",
        instructions=(
            "Tools for investigating bank onboarding cases. Read tools return data. "
            "Write tools never execute directly: they create a proposed action that a "
            "bank employee must approve."
        ),
        **auth,
    )
    server.http_auth = http
    limiter = RateLimiter(s.mcp_calls_per_minute) if http else None
    for tool in TOOLS.values():
        server.add_tool(
            _make_handler(tool, limiter),
            name=tool.llm_name,
            description=f"[{tool.kind}] {tool.description}",
        )
    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true")
    parser.add_argument("--issue-token", metavar="EMAIL")
    parser.add_argument("--scopes", nargs="+", choices=SCOPES, default=[READ])
    args = parser.parse_args()
    if args.issue_token:
        with get_sessionmaker()() as db:
            user = db.scalar(select(User).where(User.email == args.issue_token, User.is_active))
            if user is None:
                parser.error("no active user with that email address")
            print(issue_token(user, args.scopes))
        return
    if changed := check_manifest():
        parser.error(f"tools differ from the reviewed manifest: {', '.join(changed)}")
    server = build_server(http=args.http)
    if args.http:
        server.run("streamable-http", host="127.0.0.1", port=8001)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
