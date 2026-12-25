"""Turn costs into the text or JSON that the user sees."""

from collections import Counter

from cc_why.ledger import Costs

TOP = 10
SMALLEST_SHOWN = 0.05  # percent; anything less would print as 0.0%


def as_text(groups: dict[str, Costs], files: dict[str, int], days: float) -> str:
    total = sum(costs.total for costs in groups.values())
    if not total:
        return f"No priced Claude Code steps found in the last {days:g} days."
    lines = [f"Last {days:g} days: weight ${total:,.2f} at API prices (a yardstick, not a bill)"]
    for name, costs in groups.items():
        if costs.steps:
            lines += ["", *_group_lines(name, costs, files[name], total)]
    unpriced = sum(costs.unpriced_steps for costs in groups.values())
    if unpriced:
        lines += [
            "",
            f"{unpriced} steps left out: their model is not in the price list (rates.py).",
        ]
    return "\n".join(lines)


def _group_lines(name: str, costs: Costs, files: int, total: float) -> list[str]:
    def percent(amount: float) -> float:
        return 100 * amount / total

    def ranking(amounts: Counter) -> list[str]:
        shown = [(cause, percent(v)) for cause, v in amounts.most_common(TOP)]
        return [
            f"  {share:5.1f}%  {cause}{_times(costs.resaves[cause])}"
            for cause, share in shown
            if share >= SMALLEST_SHOWN
        ]

    size = costs.context_tokens / costs.steps / 1000
    return [
        f"{name.upper()}: {percent(costs.total):.0f}% of all use | {files} file(s), "
        f"{costs.steps} steps, {size:.0f}k tokens in an average step",
        f"  {percent(costs.thinking):5.1f}%  thinking",
        f"  {percent(costs.answers):5.1f}%  writing answers and tool calls",
        f"  {percent(sum(costs.reread.values())):5.1f}%  re-reading the chat at each step",
        f"  {percent(sum(costs.saved.values())):5.1f}%  saving the chat to the cache",
        "  -- what was re-read",
        *ranking(costs.reread),
        "  -- why it was saved",
        *ranking(costs.saved),
    ]


def _times(count: int) -> str:
    return f"  ({count}x)" if count else ""


def as_json(groups: dict[str, Costs], files: dict[str, int], days: float) -> dict:
    return {
        "days": days,
        "total": sum(costs.total for costs in groups.values()),
        "groups": {
            name: {"files": files[name], "total": costs.total, **vars(costs)}
            for name, costs in groups.items()
        },
    }
