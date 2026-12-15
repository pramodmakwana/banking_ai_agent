"""`python -m app.llm.check` - ping each configured stage's provider and print cost."""

from __future__ import annotations

from pydantic import BaseModel

from app.core.config import Stage
from app.llm.client import LLMClient
from app.llm.types import ChatMessage
from app.llm.usage import UsageTracker, current_tracker


class Ping(BaseModel):
    ok: bool
    model_name: str


def main() -> None:
    client = LLMClient()
    tracker = UsageTracker(budget_usd=0.05)
    current_tracker.set(tracker)
    provider, model = client.target(Stage.DEFAULT)
    print(f"default stage -> {provider}:{model}")
    result = client.structured(
        Stage.DEFAULT,
        [ChatMessage.user("Reply with ok=true and your model name.")],
        Ping,
        max_output_tokens=2000,
    )
    print("structured output:", result.model_dump())
    vectors = client.embed(["know your customer policy"])
    print(f"embedding dim: {len(vectors[0])} (EMBEDDING_DIM must match)")
    print(f"tokens: {tracker.total_usage.model_dump()}  cost: ${tracker.total_cost_usd:.5f}")


if __name__ == "__main__":
    main()
