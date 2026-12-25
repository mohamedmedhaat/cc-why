"""Command line: cc-why [--days 7] [--root FOLDER] [--json]"""

import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from cc_why import __version__
from cc_why.ledger import Costs, Ledger
from cc_why.records import ChatReader
from cc_why.report import as_json, as_text

WORKERS = 4


def default_root() -> Path:
    home = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    return Path(home) / "projects"


def find_records(root: Path, since: float) -> list[Path]:
    """Chats are PROJECT/CHAT.jsonl; their helpers lie below PROJECT/CHAT/subagents/."""
    found = [*root.glob("*/*.jsonl"), *root.glob("*/*/subagents/**/*.jsonl")]
    return [path for path in found if path.stat().st_mtime > since]


def read_costs(path: Path, since: float) -> Costs:
    with open(path, encoding="utf-8", errors="ignore") as lines:
        return Ledger(since).add_all(ChatReader(lines).steps())


def collect(paths: list[Path], since: float) -> tuple[dict[str, Costs], dict[str, int]]:
    groups = {"chats": Costs(), "helpers": Costs()}
    files = dict.fromkeys(groups, 0)
    with ProcessPoolExecutor(WORKERS) as pool:
        results = pool.map(partial(read_costs, since=since), paths, chunksize=4)
        for path, costs in zip(paths, results):
            name = "helpers" if "subagents" in path.parts else "chats"
            groups[name].add(costs)
            files[name] += costs.steps > 0
    return groups, files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cc-why", description="See what really used up your Claude Code limit."
    )
    parser.add_argument("--days", type=float, default=7, help="how far to look back (default 7)")
    parser.add_argument("--root", type=Path, default=default_root(), help="folder with the records")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument("--version", action="version", version=__version__)
    options = parser.parse_args(argv)
    if not options.root.is_dir():
        parser.error(f"no such folder: {options.root}")

    since = time.time() - options.days * 86_400
    groups, files = collect(find_records(options.root, since), since)
    if options.json:
        print(json.dumps(as_json(groups, files, options.days), indent=2))
    else:
        print(as_text(groups, files, options.days))
    return 0
