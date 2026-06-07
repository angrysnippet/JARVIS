"""Cloud brain — Claude via the Anthropic SDK (Layer 7, cloud path).

Runs an agentic tool-use loop: stream assistant text, execute any tool_use
blocks via the ToolRegistry, feed results back, and continue until the model
stops calling tools. System prompt blocks may carry cache_control for prompt
caching (set by the PromptBuilder).
"""
from __future__ import annotations

from typing import Callable

try:
    import anthropic
except ImportError:  # surfaced with a friendly message by the CLI
    anthropic = None

# Max tool-use round trips before we stop, to bound cost/runtime.
MAX_TOOL_ITERATIONS = 12


class CloudBrain:
    def __init__(self, api_key: str, model: str, max_tokens: int = 4096,
                 temperature: float = 0.3):
        if anthropic is None:
            raise RuntimeError(
                "The 'anthropic' package is not installed. Run: pip install anthropic"
            )
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    def complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        """One-shot, non-streaming, tool-free completion. Used by the memory
        writer for fact extraction."""
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            temperature=0.0,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in msg.content if b.type == "text")

    def run(
        self,
        system_blocks: list[dict],
        messages: list[dict],
        registry=None,
        on_text: Callable[[str], None] | None = None,
        on_tool: Callable[[str, dict], None] | None = None,
    ) -> str:
        """Drive the conversation to completion. Returns final assistant text.

        ``messages`` is mutated in place to include the assistant + tool turns,
        so the caller can persist the full transcript.
        """
        on_text = on_text or (lambda s: None)
        tools = registry.anthropic_schemas() if registry else []
        final_text_parts: list[str] = []

        for _ in range(MAX_TOOL_ITERATIONS):
            kwargs = dict(
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                system=system_blocks,
                messages=messages,
            )
            if tools:
                kwargs["tools"] = tools

            assistant_blocks: list[dict] = []
            turn_text = ""

            with self.client.messages.stream(**kwargs) as stream:
                for event in stream.text_stream:
                    turn_text += event
                    on_text(event)
                final_message = stream.get_final_message()

            # Reconstruct assistant content blocks for the running transcript.
            tool_uses = []
            for block in final_message.content:
                if block.type == "text":
                    assistant_blocks.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    assistant_blocks.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    })
                    tool_uses.append(block)

            messages.append({"role": "assistant", "content": assistant_blocks})
            if turn_text:
                final_text_parts.append(turn_text)

            if final_message.stop_reason != "tool_use" or not tool_uses:
                break

            # Execute tools and feed results back.
            tool_results = []
            for tu in tool_uses:
                if on_tool:
                    on_tool(tu.name, tu.input)
                result = registry.dispatch(tu.name, tu.input) if registry else \
                    "ERROR: no tool registry available"
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    "content": result,
                })
            messages.append({"role": "user", "content": tool_results})

        return "\n".join(final_text_parts).strip()
