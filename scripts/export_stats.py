#!/usr/bin/env python3
"""Publish Claude Code usage stats to stats.json, matching what /stats shows.

Like /stats, it takes completed days from ~/.claude/stats-cache.json and counts
the days after the cache's lastComputedDate live from the transcripts.

Merges with the previous stats.json so days and totals already published are
never lost, even if Claude Code later recomputes its cache from fewer transcripts.
"""

import json
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUTPUT = REPO / "stats.json"
CLAUDE_DIR = Path.home() / ".claude"
CACHE = CLAUDE_DIR / "stats-cache.json"
TOKEN_FIELDS = (
    "inputTokens",
    "outputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
)
USAGE_KEYS = dict(
    zip(
        TOKEN_FIELDS,
        (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ),
    )
)


def local_date(timestamp: str) -> str:
    return (
        datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        .astimezone()
        .strftime("%Y-%m-%d")
    )


def count_live_days(after: str, projects: Path) -> dict:
    """Usage per local day after `after`, counted from transcripts like /stats does.

    A session counts on the day of its first message; subagent files are not sessions.

    Streamed replies repeat one API response over several lines, so tokens and
    tool calls are counted once per (message id, request id).
    """
    start = (datetime.fromisoformat(after) + timedelta(days=1)).astimezone()
    days: dict = defaultdict(
        lambda: {
            "messages": 0,
            "sessions": 0,
            "toolCalls": 0,
            "models": defaultdict(lambda: dict.fromkeys(TOKEN_FIELDS, 0)),
        }
    )
    seen_lines: set = set()
    seen_responses: set = set()
    for path in projects.rglob("*.jsonl"):
        if path.stat().st_mtime < start.timestamp():
            continue
        is_session = "subagents" not in path.parts
        for line in path.open(errors="ignore"):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("type") not in ("user", "assistant") or not entry.get("timestamp"):
                continue
            date = local_date(entry["timestamp"])
            if date <= after:
                is_session = False
                continue
            if entry.get("uuid") in seen_lines:
                continue
            seen_lines.add(entry.get("uuid"))
            day = days[date]
            day["messages"] += 1
            if is_session:
                day["sessions"] += 1
                is_session = False
            if entry["type"] != "assistant":
                continue
            message = entry.get("message") or {}
            response = (message.get("id"), entry.get("requestId"))
            model = message.get("model", "")
            if response in seen_responses or not model.startswith("claude"):
                continue
            seen_responses.add(response)
            day["toolCalls"] += sum(
                1
                for block in message.get("content") or []
                if isinstance(block, dict) and block.get("type") == "tool_use"
            )
            usage = message.get("usage") or {}
            for field, key in USAGE_KEYS.items():
                day["models"][model][field] += usage.get(key) or 0
    return days


def add_live_days(data: dict, live: dict) -> dict:
    """Live days replace the cache's partial entry for the same day."""
    for date, day in live.items():
        partial = data["daily"].get(date, {})
        data["totals"]["sessions"] -= partial.get("sessions", 0)
        data["totals"]["messages"] -= partial.get("messages", 0)
        tokens_by_model = {m: sum(t.values()) for m, t in day["models"].items()}
        data["daily"][date] = {
            "date": date,
            "messages": day["messages"],
            "sessions": day["sessions"],
            "toolCalls": day["toolCalls"],
            "tokensByModel": tokens_by_model,
        }
        data["totals"]["sessions"] += day["sessions"]
        data["totals"]["messages"] += day["messages"]
        for model, tokens in day["models"].items():
            usage = data["models"].setdefault(model, dict.fromkeys(TOKEN_FIELDS, 0))
            for field in TOKEN_FIELDS:
                usage[field] += tokens[field]
    return data


def from_cache(cache: dict) -> dict:
    tokens_by_date = {
        d["date"]: d.get("tokensByModel", {}) for d in cache.get("dailyModelTokens", [])
    }
    daily = {
        d["date"]: {
            "date": d["date"],
            "messages": d.get("messageCount", 0),
            "sessions": d.get("sessionCount", 0),
            "toolCalls": d.get("toolCallCount", 0),
            "tokensByModel": tokens_by_date.get(d["date"], {}),
        }
        for d in cache.get("dailyActivity", [])
    }
    models = {
        name: {f: usage.get(f, 0) for f in TOKEN_FIELDS}
        for name, usage in cache.get("modelUsage", {}).items()
    }
    longest = cache.get("longestSession") or {}
    return {
        "firstSessionDate": cache.get("firstSessionDate", ""),
        "totals": {
            "sessions": cache.get("totalSessions", 0),
            "messages": cache.get("totalMessages", 0),
        },
        "longestSession": {
            "startedAt": longest.get("timestamp", ""),
            "durationMs": longest.get("duration", 0),
            "messages": longest.get("messageCount", 0),
        },
        "models": models,
        "daily": daily,
    }


def merge(old: dict, new: dict) -> dict:
    daily = {d["date"]: d for d in old.get("daily", [])}
    daily.update(new["daily"])

    models = {name: dict(u) for name, u in old.get("models", {}).items()}
    for name, usage in new["models"].items():
        prev = models.get(name, {})
        models[name] = {f: max(usage[f], prev.get(f, 0)) for f in TOKEN_FIELDS}

    old_totals = old.get("totals", {})
    totals = {k: max(v, old_totals.get(k, 0)) for k, v in new["totals"].items()}

    longest = new["longestSession"]
    old_longest = old.get("longestSession", {})
    if old_longest.get("durationMs", 0) > longest["durationMs"]:
        longest = old_longest

    first_dates = [d for d in (old.get("firstSessionDate"), new["firstSessionDate"]) if d]
    return {
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "firstSessionDate": min(first_dates, default=""),
        "totals": totals,
        "longestSession": longest,
        "models": dict(sorted(models.items())),
        "daily": [daily[d] for d in sorted(daily)],
    }


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True
    ).stdout


def publish() -> None:
    git("add", OUTPUT.name)
    if not git("status", "--porcelain", OUTPUT.name).strip():
        print("stats.json unchanged; nothing to push")
        return
    day = datetime.now().strftime("%Y-%m-%d")
    git("-c", "commit.gpgsign=false", "commit", "-q", "-m", f"stats: update for {day}")
    git("push", "-q", "origin", "main")
    print(f"pushed stats for {day}")


def main() -> None:
    cache = json.loads(CACHE.read_text())
    old = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}
    live = count_live_days(cache["lastComputedDate"], CLAUDE_DIR / "projects")
    merged = merge(old, add_live_days(from_cache(cache), live))
    if old and {k: v for k, v in old.items() if k != "updatedAt"} == {
        k: v for k, v in merged.items() if k != "updatedAt"
    }:
        print("no new usage since last export")
        return
    OUTPUT.write_text(json.dumps(merged, indent=2) + "\n")
    print(f"wrote {OUTPUT} ({len(merged['daily'])} days)")
    if "--no-push" not in sys.argv:
        publish()


if __name__ == "__main__":
    main()
