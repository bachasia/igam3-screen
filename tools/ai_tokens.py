# Tokens used today by the AI coding tools of this computer, read from what they log in the home folder:
#   Claude Code: ~/.claude/projects/**/*.jsonl    one line per answer, with its "usage"
#   Codex:       ~/.codex/sessions/**/*.jsonl     "token_count" events, with the running total of the session
# A token count = input + output + cache (written and read), like the totals these tools print themselves.
# Only numbers, message ids and timestamps are read; nothing leaves the computer.
# The logs are large (hundreds of MB a day): a background thread reads only what was appended since its last pass.

import datetime
import json
import os
import threading
import time
from pathlib import Path

SCAN_S = 30
CLAUDE_LOGS = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
CODEX_LOGS = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"


def _epoch(timestamp):
    try:
        return datetime.datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


class _Logs:
    """JSON-lines files of one tool: tokens of the lines dated today, each file read from where the last pass stopped"""
    marker = b""  # bytes every interesting line contains: the other lines are not parsed

    def __init__(self, folder):
        self.folder = folder
        self.reset()

    def reset(self):
        self.files = {}  # path -> {"offset": bytes already read, "tokens": tokens of today found in this file, ...}

    def available(self):
        return self.folder.is_dir()

    def total(self):
        return sum(state["tokens"] for state in self.files.values())

    def scan(self, day_start):
        for path in self.folder.rglob("*.jsonl"):
            try:
                stat = path.stat()
                if stat.st_mtime < day_start:
                    continue
                state = self.files.get(path)
                if state is None or stat.st_size < state["offset"]:  # new today, or rewritten from the start
                    state = self.files[path] = {"offset": 0, "tokens": 0}
                if stat.st_size == state["offset"]:
                    continue
                with open(path, "rb") as f:
                    f.seek(state["offset"])
                    for line in f:
                        if not line.endswith(b"\n"):
                            break  # still being written: read it at the next pass
                        state["offset"] += len(line)
                        if self.marker in line:
                            try:
                                self.add(json.loads(line), state, day_start)
                            except (ValueError, TypeError, AttributeError):
                                pass
            except OSError:
                pass

    def add(self, entry, state, day_start):
        raise NotImplementedError


class _ClaudeCode(_Logs):
    marker = b'"usage"'

    def reset(self):
        super().reset()
        # One answer is logged several times (once per part, again in resumed and sub-agent sessions) with a
        # usage that only grows: count each answer once, at its highest value
        self.answers = {}

    def add(self, entry, state, day_start):
        message = entry.get("message") or {}
        usage = message.get("usage")
        if not usage or _epoch(entry.get("timestamp")) < day_start:
            return
        tokens = sum(int(usage.get(key) or 0) for key in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                                          "cache_read_input_tokens"))
        answer = (message.get("id"), entry.get("requestId"))
        if answer == (None, None):
            state["tokens"] += tokens
            return
        counted = self.answers.get(answer, 0)
        if tokens > counted:
            self.answers[answer] = tokens
            state["tokens"] += tokens - counted


class _Codex(_Logs):
    marker = b'"token_count"'

    def add(self, entry, state, day_start):
        payload = entry.get("payload") or {}
        info = payload.get("info")
        if payload.get("type") != "token_count" or not info:
            return
        total = int((info.get("total_token_usage") or {}).get("total_tokens") or 0)
        # The event repeats the running total of the session: what was used since the previous event is the difference
        used = total - state.get("session_total", 0)
        if used < 0:  # the session total started again
            used = int((info.get("last_token_usage") or {}).get("total_tokens") or 0)
        state["session_total"] = total
        if _epoch(entry.get("timestamp")) >= day_start:
            state["tokens"] += used


class TodayTokens:
    def __init__(self):
        self.sources = {"claude": _ClaudeCode(CLAUDE_LOGS), "codex": _Codex(CODEX_LOGS)}
        self.values = {name: None for name in self.sources}  # None until the first pass is done
        self.day = None
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            today = datetime.date.today()
            if today != self.day:  # midnight: start again from zero
                self.day = today
                for source in self.sources.values():
                    source.reset()
            day_start = datetime.datetime.combine(today, datetime.time()).timestamp()
            for name, source in self.sources.items():
                if source.available():
                    source.scan(day_start)
                    self.values[name] = source.total()
                else:
                    self.values[name] = 0
            time.sleep(SCAN_S)


_today = None


def today(name):
    """Tokens used today by "claude" or "codex"; None while the logs are read for the first time"""
    global _today
    if _today is None:
        _today = TodayTokens()
    return _today.values[name]


def short(tokens):
    """950, 12.3K, 45.6M, 1.23B"""
    if tokens is None:
        return "…"
    for limit, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if tokens >= limit:
            value = tokens / limit
            return f"{value:.2f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
    return str(int(tokens))


if __name__ == "__main__":
    counter = TodayTokens()
    while None in counter.values.values():
        time.sleep(0.2)
    for tool, value in counter.values.items():
        print(f"{tool:<7} {short(value):>8}  ({value})")
