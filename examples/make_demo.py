"""Write made-up Claude Code records, so that cc-why can be tried without real ones.

python examples/make_demo.py demo
cc-why --root demo
"""

import json
import random
import sys
import time
from pathlib import Path

MINUTE = 60
HOUR = 3_600
OPENING = {"system": 6_000, "tools": 14_000, "instructions": 5_000}


class DemoChat:
    """A chat that keeps its own cache, the way Claude Code does."""

    def __init__(self, model: str, start: float, seed: int, cache: str = "1h"):
        self.model, self.clock, self.cache = model, start, cache
        self.random = random.Random(seed)
        self.records: list[dict] = []
        self.context = 0
        self.new = sum(OPENING.values())
        self.answers = 0
        self.last_step = start
        self._add(
            "api-request-shape",
            shape={
                "system": [{"text": filler(OPENING["system"])}],
                "tools": [{"name": "Bash", "description": filler(OPENING["tools"])}],
            },
        )
        rules = {"type": "instructions"}
        self._add(
            "attachment", attachment=rules, rendered=[{"content": filler(OPENING["instructions"])}]
        )

    def ask(self, tokens: int = 60, pause: float = 2 * MINUTE) -> None:
        self.clock += pause
        self.new += tokens
        self._add("user", message={"content": filler(tokens)})

    def step(self, tool: str, result_tokens: int, output: int = 600) -> None:
        """One request to the model, followed by the result of the tool it called."""
        self.clock += self.random.uniform(10, 40)
        self.answers += 1
        lifetime = HOUR if self.cache == "1h" else 5 * MINUTE
        expired = self.clock - self.last_step > lifetime
        reread = 0 if expired else self.context
        saved = self.context + self.new - reread
        call = f"call-{self.answers}"
        self._add(
            "assistant",
            message={
                "id": f"answer-{self.random.random()}",
                "model": self.model,
                "content": [{"type": "tool_use", "id": call, "name": tool, "input": {}}],
                "usage": {
                    "input_tokens": 3,
                    "output_tokens": output,
                    "output_tokens_details": {"thinking_tokens": output // 3},
                    "cache_read_input_tokens": reread,
                    "cache_creation": {f"ephemeral_{self.cache}_input_tokens": saved},
                },
            },
        )
        self.last_step = self.clock
        self.context += self.new
        self.new = output + result_tokens
        result = {"type": "tool_result", "tool_use_id": call, "content": filler(result_tokens)}
        self._add("user", message={"content": [result]})

    def summarise(self, summary_tokens: int) -> None:
        self._add("system", subtype="compact_boundary")
        self._add("user", message={"content": filler(summary_tokens)}, isCompactSummary=True)
        self.context, self.new = 0, sum(OPENING.values()) + summary_tokens

    def _add(self, kind: str, **fields) -> None:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.clock))
        self.records.append({"type": kind, "timestamp": stamp, **fields})

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(record) + "\n" for record in self.records))


def filler(tokens: int) -> str:
    return "demo" * tokens  # about four characters make one token


def write_demo(root: Path, now: float) -> None:
    long_chat = DemoChat("claude-opus-5-6", now - 40 * HOUR, seed=1)
    for part in range(4):
        long_chat.ask(pause=2 * HOUR if part else 0)  # a break longer than the cache lives
        for _ in range(25):
            long_chat.step("Bash", result_tokens=900)
            long_chat.step("Read", result_tokens=2_200)
        if part == 2:
            long_chat.summarise(8_000)
    long_chat.save(root / "web-shop" / "long-chat.jsonl")

    short_chat = DemoChat("claude-sonnet-5-6", now - 9 * HOUR, seed=2)
    for _ in range(3):
        short_chat.ask()
        for _ in range(6):
            short_chat.step("Grep", result_tokens=700)
    short_chat.save(root / "weather-app" / "short-chat.jsonl")

    helper = DemoChat("claude-sonnet-5-6", now - 38 * HOUR, seed=3, cache="5m")
    helper.ask(400)
    for _ in range(20):
        helper.step("WebFetch", result_tokens=3_000)
    helper.save(root / "web-shop" / "long-chat" / "subagents" / "agent-1.jsonl")


if __name__ == "__main__":
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "demo")
    write_demo(folder, time.time())
    print(f"Made-up records written to {folder}")
