"""Follow every token of one chat: what brought it in, and what it cost afterwards.

A chat is sent to the model again at every step, so a file that was read once is
paid for many times. The ledger keeps, for each source, how many tokens of the
present context came from it, and charges each step's cost to those sources.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from cc_why.rates import CACHE_WRITE_1H, CACHE_WRITE_5M, Rate, rate_for
from cc_why.records import Step

SUMMARY = "summary of the old chat"
OWN_WORDS = "Claude's own answers and tool calls"
UNKNOWN = "other"

# A step that saves this much of its context again did not just add something new.
RESAVE_SHARE = 0.4
RESAVE_MIN_TOKENS = 15_000
# A context that shrinks by more than this was summarised, even without a marker.
SHRINK_SHARE = 0.25
# The cache lives 5 minutes or 1 hour; a few seconds are left for the request itself.
FIVE_MINUTES = 290
ONE_HOUR = 3_500


@dataclass
class Costs:
    """Cost of one or many chats in US dollars, split by cause."""

    steps: int = 0
    unpriced_steps: int = 0
    context_tokens: int = 0
    thinking: float = 0.0
    answers: float = 0.0
    reread: Counter = field(default_factory=Counter)  # by source
    saved: Counter = field(default_factory=Counter)  # by cause
    resaves: Counter = field(default_factory=Counter)  # how many times, by cause

    @property
    def writing(self) -> float:
        return self.thinking + self.answers

    @property
    def total(self) -> float:
        return self.writing + sum(self.reread.values()) + sum(self.saved.values())

    def add(self, other: "Costs") -> None:
        for name, value in vars(other).items():
            if isinstance(value, Counter):
                getattr(self, name).update(value)
            else:
                setattr(self, name, getattr(self, name) + value)


def share_out(amount: float, weights: Counter) -> Counter:
    """Split an amount in proportion to the weights."""
    total = sum(weights.values())
    if not total:
        return Counter({UNKNOWN: amount})
    return Counter({name: amount * weight / total for name, weight in weights.items()})


class Ledger:
    def __init__(self, since: float = 0.0):
        self.since = since
        self.costs = Costs()
        self.context: Counter = Counter()  # tokens now in the chat, by source
        self.start_tokens = 0
        self.previous: Step | None = None

    def add_all(self, steps: Iterable[Step]) -> Costs:
        for step in steps:
            self.add(step)
        return self.costs

    def add(self, step: Step) -> None:
        rate = rate_for(step.model, step.context)
        counts = step.time >= self.since  # older steps still shape the context
        if rate is None:
            self.costs.unpriced_steps += counts
            return
        summarised = self._update_context(step)
        if counts:
            self._charge(step, rate, summarised)
        self.previous = step

    def _update_context(self, step: Step) -> bool:
        """Bring the ledger up to this step; return True after a summary."""
        size = step.context
        if self.previous is None:
            self.context = share_out(size, step.arrived)
            self.start_tokens = size
            return False
        growth = size - self.previous.context
        if step.after_summary or growth < -SHRINK_SHARE * self.previous.context:
            self._restart_from_summary(size)
            return True
        if growth < 0:
            self.context = share_out(size, self.context)
            return False
        own = min(self.previous.tokens("output_tokens"), growth)
        self.context[OWN_WORDS] += own
        self.context.update(share_out(growth - own, step.arrived))
        return False

    def _restart_from_summary(self, size: int) -> None:
        """Only the opening texts survive a summary; the rest is the summary itself."""
        opening = Counter({k: v for k, v in self.context.items() if k.startswith("start")})
        kept = min(self.start_tokens, size)
        if sum(opening.values()) > kept:
            opening = share_out(kept, opening)
        opening[SUMMARY] += max(size - sum(opening.values()), 0)
        self.context = opening

    def _charge(self, step: Step, rate: Rate, summarised: bool) -> None:
        costs = self.costs
        costs.steps += 1
        costs.context_tokens += step.context

        output = step.tokens("output_tokens")
        thinking = min(step.thinking, output)
        costs.thinking += thinking * rate.output / 1e6
        costs.answers += (output - thinking) * rate.output / 1e6

        read = step.tokens("cache_read_input_tokens") * rate.cache_read
        uncached = step.tokens("input_tokens") * rate.input
        costs.reread.update(share_out((read + uncached) / 1e6, self.context))

        short, long = step.cache_writes
        save_cost = (short * CACHE_WRITE_5M + long * CACHE_WRITE_1H) * rate.input / 1e6
        self._charge_save(step, save_cost, summarised)

    def _charge_save(self, step: Step, cost: float, summarised: bool) -> None:
        saved = sum(step.cache_writes)
        if self.previous is None:
            self.costs.saved["first save of a new chat"] += cost
        elif saved > RESAVE_SHARE * step.context and saved > RESAVE_MIN_TOKENS:
            cause = self._resave_cause(step, summarised)
            self.costs.saved[f"saved again: {cause}"] += cost
            self.costs.resaves[f"saved again: {cause}"] += 1
        else:
            own = min(self.previous.tokens("output_tokens"), saved) / max(saved, 1)
            self.costs.saved[f"new: {OWN_WORDS}"] += cost * own
            for source, part in share_out(cost * (1 - own), step.arrived).items():
                self.costs.saved[f"new: {source}"] += part

    def _resave_cause(self, step: Step, summarised: bool) -> str:
        if summarised:
            return "after a summary"
        if (step.model, step.effort) != (self.previous.model, self.previous.effort):
            return "model or effort switch"
        pause = step.time - self.previous.time
        short, long = step.cache_writes
        if pause > ONE_HOUR:
            return "pause over 1 hour"
        if pause > FIVE_MINUTES and short > long:
            return "pause of 5 to 60 minutes"
        return "other"
