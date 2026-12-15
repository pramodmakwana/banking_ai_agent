"""Provider-neutral LLM layer (NF-1 to NF-6).

Agent code talks to ``LLMClient`` only. Which provider and model serve a stage
is configuration, so the same graph runs on Ollama, OpenAI or Claude.
"""

from app.llm.client import LLMClient, get_llm_client
from app.llm.types import ChatMessage, ChatResponse, ToolCall, ToolSpec, Usage

__all__ = [
    "ChatMessage",
    "ChatResponse",
    "LLMClient",
    "ToolCall",
    "ToolSpec",
    "Usage",
    "get_llm_client",
]
