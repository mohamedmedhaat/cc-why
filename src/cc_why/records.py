"""Read one chat record (.jsonl) as a series of steps.

A step is one request to the model. Each step carries what arrived in the chat
since the step before it, measured in characters and grouped by source.
"""

import calendar
import json
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

# Pictures and documents are stored as base64, so their length says nothing about
# tokens. These are typical sizes, written as the same number of text characters.
IMAGE_CHARS = 5_500
DOCUMENT_CHARS = 20_000

ATTACHMENT_SOURCES = {
    "skill_listing": "start: skill list",
    "deferred_tools_delta": "start: tool name list",
    "mcp_instructions_delta": "start: MCP instructions",
    "instructions": "start: CLAUDE.md and memory",
    "agent_listing_delta": "start: helper list",
    "auto_mode_rules": "start: auto-mode rules",
    "hook_success": "hook texts",
    "hook_additional_context": "hook texts",
    "hook_blocking_error": "hook texts",
    "queued_command": "your messages",
    "invoked_skills": "skill texts",
    "compact_file_reference": "summary of the old chat",
    "file": "summary of the old chat",
}
TOOL_SOURCES = {
    "Bash": "result: shell",
    "Read": "result: file reads",
    "Grep": "result: file reads",
    "Glob": "result: file reads",
    "Agent": "result: helper reports",
    "Task": "result: helper reports",
    "Skill": "skill texts",
    "ToolSearch": "result: tool loading",
}
APP_TOOL_PREFIXES = ("mcp__ccd", "mcp__Claude_Browser", "mcp__claude-artifacts")


@dataclass
class Step:
    id: str
    time: float
    model: str
    effort: str | None
    usage: dict
    arrived: Counter
    after_summary: bool = False

    def tokens(self, name: str) -> int:
        return self.usage.get(name) or 0

    @property
    def cache_writes(self) -> tuple[int, int]:
        """Tokens saved for 5 minutes and for 1 hour."""
        detail = self.usage.get("cache_creation") or {}
        short = detail.get("ephemeral_5m_input_tokens", 0)
        long = detail.get("ephemeral_1h_input_tokens", 0)
        if not (short or long):
            long = self.tokens("cache_creation_input_tokens")
        return short, long

    @property
    def context(self) -> int:
        """Everything the model had to look at in this step."""
        read = self.tokens("cache_read_input_tokens")
        return read + sum(self.cache_writes) + self.tokens("input_tokens")

    @property
    def thinking(self) -> int:
        detail = self.usage.get("output_tokens_details") or {}
        return detail.get("thinking_tokens") or 0


@dataclass
class ChatReader:
    """Turns the lines of one record into finished steps."""

    lines: Iterator[str]
    effort: str | None = None
    current: Step | None = None
    waiting: Counter = field(default_factory=Counter)  # arrived, not yet sent to the model
    opening: Counter = field(default_factory=Counter)  # system prompt and tool list
    tool_names: dict = field(default_factory=dict)
    summarised: bool = False
    started: bool = False

    def steps(self) -> Iterator[Step]:
        for line in self.lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue  # a line that is still being written
            finished = self._read(record)
            if finished:
                yield finished
        if self.current:
            yield self.current

    def _read(self, record: dict) -> Step | None:
        """Take in one record; return the step that it closes, if any."""
        kind = record.get("type")
        if kind == "assistant":
            return self._read_answer(record)
        if kind == "system" and record.get("subtype") == "compact_boundary":
            self.summarised = True
            finished, self.current = self.current, None
            return finished
        if kind == "user":
            self.waiting.update(self._user_sources(record))
        elif kind == "attachment":
            self.waiting.update(self._attachment_sources(record))
        elif kind == "api-request":
            output = record.get("params", {}).get("output_config") or {}
            self.effort = output.get("effort")
        elif kind == "api-request-shape" and not self.started and not self.opening:
            self.opening = opening_sources(record.get("shape") or {})
        return None

    def _read_answer(self, record: dict) -> Step | None:
        message, stamp = record.get("message") or {}, record.get("timestamp")
        usage = message.get("usage")
        if not usage or not stamp or message.get("model") == "<synthetic>":
            return None
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                self.tool_names[block["id"]] = block["name"]
        if self.current and self.current.id == message["id"]:
            # One answer is stored as several records; the largest count is the final one.
            if (usage.get("output_tokens") or 0) >= self.current.tokens("output_tokens"):
                self.current.usage = usage
            return None
        if not self.started:
            self.waiting.update(self.opening)
            self.started = True
        finished = self.current
        self.current = Step(
            id=message["id"],
            time=parse_time(stamp),
            model=message.get("model") or "",
            effort=self.effort,
            usage=usage,
            arrived=self.waiting,
            after_summary=self.summarised,
        )
        self.waiting, self.summarised = Counter(), False
        return finished

    def _attachment_sources(self, record: dict) -> Counter:
        rendered = [r.get("content") for r in record.get("rendered") or [] if isinstance(r, dict)]
        source = ATTACHMENT_SOURCES.get(record["attachment"].get("type"), "app reminders")
        if self.started:
            source = source.replace("start: ", "added later: ")
        return +Counter({source: text_length(rendered)})

    def _user_sources(self, record: dict) -> Counter:
        content = (record.get("message") or {}).get("content")
        if isinstance(content, str):
            source = (
                "summary of the old chat" if record.get("isCompactSummary") else "your messages"
            )
            return Counter({source: len(content)})
        found = Counter()
        for block in content or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                found.update(self._result_sources(block))
            elif block.get("type") == "image":
                found["pictures"] += IMAGE_CHARS
            else:
                is_skill = (
                    record.get("isMeta")
                    and "Base directory for this skill" in str(block.get("text", ""))[:200]
                )
                found["skill texts" if is_skill else "your messages"] += text_length(block)
        return found

    def _result_sources(self, block: dict) -> Counter:
        content = block.get("content")
        parts = content if isinstance(content, list) else []
        pictures = IMAGE_CHARS * sum(
            isinstance(part, dict) and part.get("type") == "image" for part in parts
        )
        source = tool_source(self.tool_names.get(block.get("tool_use_id"), "?"))
        found = Counter({source: text_length(content) - pictures})
        if pictures:
            found["pictures"] += pictures
        return found


def parse_time(stamp: str) -> float:
    return calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))


def tool_source(name: str) -> str:
    if name in TOOL_SOURCES:
        return TOOL_SOURCES[name]
    if "chrome" in name or "Claude_Browser" in name:
        return "result: browser"
    if name.startswith("mcp__ccd"):
        return "result: app tools"
    if name.startswith("mcp__"):
        return "result: MCP tools"
    return "result: other tools"


def opening_sources(shape: dict) -> Counter:
    """Sizes of the system prompt and of the tool list, which every chat starts with."""
    found = Counter()
    for block in shape.get("system") or []:
        found["start: system prompt"] += len(json.dumps(block))
    for tool in shape.get("tools") or []:
        name = tool.get("name") or ""
        is_mcp = name.startswith("mcp__") and not name.startswith(APP_TOOL_PREFIXES)
        found["start: MCP tools" if is_mcp else "start: built-in tools"] += len(json.dumps(tool))
    return found


def text_length(content) -> int:
    """Characters the model sees in a piece of content."""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(text_length(part) for part in content)
    if isinstance(content, dict):
        kind = content.get("type")
        if kind == "image":
            return IMAGE_CHARS
        if kind == "document":
            return DOCUMENT_CHARS
        seen = ("text", "content", "input", "thinking", "source")
        return sum(text_length(v) for k, v in content.items() if kind == "tool_use" or k in seen)
    return 0
