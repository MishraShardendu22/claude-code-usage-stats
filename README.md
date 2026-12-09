# claude-code-usage-stats

My Claude Code usage, published nightly to `stats.json` and shown on [mishrashardendu22.dev/claude](https://mishrashardendu22.dev/claude).

## How it updates

A systemd user timer runs `scripts/export_stats.py` at 23:45 every night (or at next boot if the laptop was off). Like Claude Code's `/stats`, it takes completed days from `~/.claude/stats-cache.json` and counts newer days live from the transcripts in `~/.claude/projects`. It merges the result with the existing `stats.json` and pushes only when something changed.

The merge never drops a day or lowers a total, so deleting old Claude Code transcripts cannot erase published history.

## Setup

```bash
mkdir -p ~/.config/systemd/user
ln -sf "$PWD/systemd/claude-usage-stats.service" "$PWD/systemd/claude-usage-stats.timer" ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now claude-usage-stats.timer
```

Run it now: `systemctl --user start claude-usage-stats.service`. Logs: `journalctl --user -u claude-usage-stats.service`.

## `stats.json`

| Field | Meaning |
|---|---|
| `totals` | All-time sessions and messages |
| `models` | All-time input, output, cache-read and cache-write tokens per model |
| `daily[]` | Per day: messages, sessions, tool calls, tokens per model |
| `longestSession` | Start time, duration (ms) and message count |

Session IDs, prompts and project names are never exported.
