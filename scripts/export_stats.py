#!/usr/bin/env python3
"""Publish Claude Code usage stats from ~/.claude/stats-cache.json to stats.json.

Merges with the previous stats.json so days and totals already published are
never lost, even if Claude Code later recomputes its cache from fewer transcripts.
"""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUTPUT = REPO / "stats.json"
CACHE = Path.home() / ".claude" / "stats-cache.json"
TOKEN_FIELDS = (
    "inputTokens",
    "outputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
)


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
    merged = merge(old, from_cache(cache))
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
