"""One line for each release, so that the kit is judged by numbers: what the owner found, what ran twice, what was looked at, what it cost.

kit.py notes what happens in events.jsonl; here it is counted, from the release before until this one. From the sessions that used ./dev only
two things are taken: how many tokens they used, and which of ./dev look's pictures they opened.
"""
import collections
import json
from pathlib import Path

SESSIONS = Path.home() / ".claude/projects"
# What a token weighs beside one that is read for the first time: read again a tenth, written five times.
WEIGHT = {"input_tokens": 1, "cache_creation_input_tokens": 1, "cache_read_input_tokens": 0.1, "output_tokens": 5}


def rows(path: Path) -> list[dict]:
    out = []
    try:
        with path.open() as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass  # half written
    except OSError:
        pass
    return [r for r in out if isinstance(r, dict)]


def used(sessions: set[str], since: str, pictures: set[str], root: Path) -> tuple[float, set[str]]:
    """Weighted tokens of these sessions and their sub-agents since then, and the pictures they opened."""
    usage, opened = {}, set()
    for s in sessions:
        for path in [*root.glob(f"*/{s}.jsonl"), *root.glob(f"*/{s}/**/*.jsonl")]:
            for r in rows(path):
                m = r.get("message")
                if not isinstance(m, dict) or str(r.get("timestamp", "")) < since:
                    continue
                if isinstance(u := m.get("usage"), dict):
                    usage[m.get("id")] = sum(w * (u.get(k) or 0) for k, w in WEIGHT.items())  # one answer takes several lines; the last is whole
                for c in m.get("content") if isinstance(m.get("content"), list) else []:
                    if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Read":
                        opened.add(str((c.get("input") or {}).get("file_path")))
    return sum(usage.values()), opened & pictures


def line(events: list[dict], before: dict | None, now: dict, mistakes: list[dict], known: list[dict], screens: int, root: Path = SESSIONS) -> dict:
    """before: the line of the last release. known: the mistakes that release had already written down."""
    since = (before or {}).get("at", "")
    events = [e for e in events if e["at"] > since]
    checks = [e for e in events if e["kind"] == "check"]
    had = {m["what"] for m in known}
    new = [m for m in mistakes if m["what"] not in had]
    seen = collections.Counter((e["tree"], part) for e in checks for part in e["ran"])
    looks = [e for e in events if e["kind"] == "look"]
    pictures = {p for e in looks for p in e["pictures"]}
    sessions = {e["session"] for e in events if e.get("session")}
    tokens, opened = used(sessions, since, pictures, root)
    return now | {
        "since": since or None,
        "ownerFound": [m["what"] for m in new if m["foundBy"] == "owner"],  # in the releases before this one
        "foundBy": dict(collections.Counter(m["foundBy"] for m in new)),
        "checks": len(checks),
        "checksFailed": sum(bool(e["failed"] or e["chance"]) for e in checks),
        "reruns": sum(n - 1 for n in seen.values()),  # a part that ran again on the very same content
        "byChance": sorted({p for e in checks for p in e["chance"]}),
        "causes": [f'{e["part"]}: {e["cause"]}' for e in events if e["kind"] == "cause"],
        "screensChanged": screens,
        "picturesTaken": len(pictures),
        "picturesOpened": len(opened),
        "tokens": round(tokens),
        "sessions": len(sessions),
    }


def say(r: dict) -> str:
    n = len(r["ownerFound"])
    return (
        f'{r["at"]} {r["commit"][:8]}: the owner found {n}, {r["checks"]} checks ({r["checksFailed"]} failed), {r["reruns"]} parts run again, {len(r["byChance"])} by chance, '
        f'{r["picturesOpened"]} of {r["picturesTaken"]} pictures opened, {r["tokens"] / 1e6:.1f} million tokens (weighted)'
    )
