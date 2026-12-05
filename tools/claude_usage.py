# How much of the Claude subscription is used: the 5-hour session and the week, with their reset times, as Claude Code
# shows them in /usage. Read from the endpoint Claude Code itself calls, with the sign-in Claude Code keeps in the
# macOS Keychain ("Claude Code-credentials", or "Claude Code-credentials-<hash>" for another config folder).
# The token is only read, never refreshed or written: Claude Code renews it whenever it runs. Never logged or printed.

import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
SERVICE = "Claude Code-credentials"
POLL_S = 180  # the numbers move slowly; a faster poll only earns 429 answers
RETRY_S = 60
VERSION = (Path(__file__).resolve().parent.parent / "VERSION").read_text().strip()


def _security(*args):
    try:
        return subprocess.run(["security", *args], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _services():
    """Names of the Claude Code sign-ins in the login keychain (attributes only, no secret is read here)"""
    result = _security("dump-keychain")
    names = set(re.findall(r'"svce"<blob>="(' + re.escape(SERVICE) + r'(?:-[0-9a-f]{8})?)"', result.stdout if result else ""))
    return sorted(names) or [SERVICE]


def _credentials(service):
    result = _security("find-generic-password", "-a", os.environ.get("USER", ""), "-w", "-s", service)
    if not result or result.returncode:
        return None
    raw = result.stdout.strip()
    for decode in (lambda r: r, lambda r: bytes.fromhex(r).decode()):  # some versions store it hex-encoded
        try:
            data = json.loads(decode(raw))
            break
        except (ValueError, UnicodeDecodeError):
            data = None
    if not isinstance(data, dict):
        return None
    oauth = data.get("claudeAiOauth", data)
    token = oauth.get("accessToken") if isinstance(oauth, dict) else None
    return (token, (oauth.get("expiresAt") or 0) / 1000, oauth.get("subscriptionType")) if token else None


def pick_token():
    """(token, plan) of the sign-in that stays valid the longest, or None"""
    found = [c for c in (_credentials(s) for s in _services()) if c and c[1] > time.time() + 30]
    if not found:
        return None
    token, _, plan = max(found, key=lambda c: c[1])
    return token, plan


def _epoch(text):
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _window(data):
    """{"percent", "resets"} of one limit; a session not started yet has no reset time (or one already past)"""
    if not isinstance(data, dict):
        return None
    resets = _epoch(data.get("resets_at")) if data.get("resets_at") else None
    if resets is None or resets <= time.time():
        return {"percent": 0.0, "resets": None}
    return {"percent": float(data.get("utilization") or 0), "resets": resets}


class Usage:
    """state: "loading", "ok", "signed_out" (no valid sign-in), "error"; session/week kept from the last good answer"""

    def __init__(self):
        self.state, self.session, self.week, self.plan, self.updated = "loading", None, None, None, None
        if sys.platform == "darwin":
            threading.Thread(target=self._loop, daemon=True).start()
        else:
            self.state = "signed_out"

    def _loop(self):
        while True:
            time.sleep(self.fetch())

    def fetch(self):
        """One request; returns the seconds to wait before the next"""
        picked = pick_token()
        if not picked:
            self.state = "signed_out"
            return RETRY_S
        token, plan = picked
        request = urllib.request.Request(USAGE_URL, headers={
            "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": f"igam3-screen/{VERSION}", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = json.loads(response.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    return max(RETRY_S, int(e.headers.get("retry-after") or 0))
                except ValueError:
                    return POLL_S
            self.state = "signed_out" if e.code in (401, 403) else "error"
            return RETRY_S
        except (OSError, ValueError):
            self.state = "error" if self.updated is None else self.state
            return RETRY_S
        self.session, self.week = _window(data.get("five_hour")), _window(data.get("seven_day"))
        self.plan, self.updated, self.state = plan, time.time(), "ok"
        return POLL_S


_usage = None


def usage():
    global _usage
    if _usage is None:
        _usage = Usage()
    return _usage


if __name__ == "__main__":
    u = Usage.__new__(Usage)
    u.state, u.session, u.week, u.plan, u.updated = "loading", None, None, None, None
    u.fetch()
    print(u.state, u.plan, u.session, u.week)
