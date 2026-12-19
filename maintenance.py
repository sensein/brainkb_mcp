"""Maintenance mode for the BrainKB MCP: tell callers when the service is down for
maintenance or an upgrade, instead of letting them hit unexplained errors.

The state is one small JSON file (MCP_MAINTENANCE_FILE). The server reads it on
every request, with a short cache, so it can be switched on and off WITHOUT a
restart, either from this CLI inside the container or by an Admin/SuperAdmin
through the brainkb_set_maintenance tool:

    docker exec brainkb-mcp python maintenance.py on --until 1h \
        --message "Upgrading the BrainKB stack."
    docker exec brainkb-mcp python maintenance.py schedule --at 2026-12-20T14:00Z \
        --until 2026-12-20T15:00Z --message "Planned database upgrade."
    docker exec brainkb-mcp python maintenance.py on --read-only
    docker exec brainkb-mcp python maintenance.py status
    docker exec brainkb-mcp python maintenance.py off

The three phases a caller can see:

  ok           no file, or nothing announced: normal service.
  scheduled    starts_at is in the future. Everything still works; each tool
               result carries a `maintenance_notice` so the agent can warn the user.
  maintenance  starts_at has passed (or none was given). Tool calls are refused
               with a structured, retryable 503 explaining why and until when.
               With read_only, reads keep working and only writes are refused.
               Verified Admin/SuperAdmin callers are let through so they can check
               the upgrade before it is announced as finished.

Maintenance never ends by itself: past ends_at the notice says the work is running
late, until someone runs `off`. An upgrade that overruns is common, and silently
reopening writes against a half-migrated backend is worse than a stale notice.

This module covers the time the MCP process is UP. While the container itself is
being replaced nothing here can answer; the reverse proxy has to (see
deploy/maintenance.html and the README section "Maintenance mode").
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

DEFAULT_MESSAGE = "BrainKB is down for scheduled maintenance."
_DEFAULT_DIR = "/var/lib/brainkb-mcp"
_CACHE_SEC = 2.0
# Retry hint when no end time was given, or the given one has already passed.
_FALLBACK_RETRY_SEC = 300


def state_path() -> str:
    """Where the state lives. The server and the CLI resolve this the same way, so
    `docker exec ... python maintenance.py on` reaches the running server."""
    explicit = os.getenv("MCP_MAINTENANCE_FILE", "").strip()
    if explicit:
        return explicit
    if os.path.isdir(_DEFAULT_DIR) and os.access(_DEFAULT_DIR, os.W_OK):
        return os.path.join(_DEFAULT_DIR, "maintenance.json")
    return os.path.join(tempfile.gettempdir(), "brainkb-mcp", "maintenance.json")


# --------------------------------------------------------------------------- #
# time parsing
# --------------------------------------------------------------------------- #
_REL = re.compile(r"^\+?(\d+)\s*([smhd])$", re.I)
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def parse_when(value: Optional[str], *, now: Optional[datetime] = None) -> Optional[str]:
    """'now', a relative offset ('30m', '2h', '1d') or an ISO-8601 time -> an ISO
    UTC string ('2026-12-20T14:00:00Z'). Empty -> None. A time without an offset
    is read as UTC. Raises ValueError on anything else."""
    if value is None or not str(value).strip():
        return None
    v = str(value).strip()
    now = now or datetime.now(timezone.utc)
    if v.lower() == "now":
        dt = now
    elif _REL.match(v):
        n, unit = _REL.match(v).groups()  # type: ignore[union-attr]
        dt = now + timedelta(**{_UNITS[unit.lower()]: int(n)})
    else:
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00").replace("z", "+00:00"))
        except ValueError:
            raise ValueError(f"not a time: {v!r} (use ISO-8601 like 2026-12-20T14:00Z, "
                             "or a relative offset like 30m, 2h, 1d)") from None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return _iso(dt)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ts(iso: Optional[str]) -> Optional[float]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# state file
# --------------------------------------------------------------------------- #
_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {"at": 0.0, "sig": None, "raw": None}


def _read_raw() -> Optional[Dict[str, Any]]:
    """The stored state, or None when maintenance is off. Cached for _CACHE_SEC and
    re-read when the file changes, so a per-request check costs ~nothing."""
    path = state_path()
    mono = time.monotonic()
    with _LOCK:
        if mono - _CACHE["at"] < _CACHE_SEC:
            return _CACHE["raw"]
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        sig, raw = None, None
    except OSError:
        sig, raw = "unreadable", {"message": DEFAULT_MESSAGE, "_unreadable": True}
    else:
        with _LOCK:
            if sig == _CACHE["sig"]:
                _CACHE["at"] = mono
                return _CACHE["raw"]
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                raise ValueError("not an object")
        except (OSError, ValueError):
            # Someone put a file there, so they meant maintenance. Failing open
            # (ignoring it) would reopen a service an operator just closed.
            raw = {"message": DEFAULT_MESSAGE, "_unreadable": True}
    with _LOCK:
        _CACHE.update(at=mono, sig=sig, raw=raw)
    return raw


def _invalidate() -> None:
    with _LOCK:
        _CACHE.update(at=0.0, sig=None, raw=None)


def set_state(message: str = "", starts_at: Optional[str] = None,
              ends_at: Optional[str] = None, read_only: bool = False,
              set_by: str = "") -> Dict[str, Any]:
    """Announce or start maintenance (atomically replaces any previous state).
    starts_at/ends_at take anything parse_when accepts."""
    start, end = parse_when(starts_at), parse_when(ends_at)
    if start and end and _ts(end) <= _ts(start):  # type: ignore[operator]
        raise ValueError("ends_at must be after starts_at")
    raw = {
        "message": (message or "").strip()[:500] or DEFAULT_MESSAGE,
        "starts_at": start,
        "ends_at": end,
        "read_only": bool(read_only),
        "set_by": (set_by or "").strip()[:200] or None,
        "set_at": _iso(datetime.now(timezone.utc)),
    }
    path = state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".maintenance.", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(raw, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _invalidate()
    return status()


def clear() -> bool:
    """End maintenance. True if there was something to clear."""
    try:
        os.unlink(state_path())
        found = True
    except FileNotFoundError:
        found = False
    _invalidate()
    return found


# --------------------------------------------------------------------------- #
# what callers see
# --------------------------------------------------------------------------- #
def status(now: Optional[float] = None) -> Dict[str, Any]:
    """The public view: safe to show anonymous callers (no set_by)."""
    raw = _read_raw()
    if not raw:
        return {"status": "ok", "active": False}
    now = time.time() if now is None else now
    start, end = _ts(raw.get("starts_at")), _ts(raw.get("ends_at"))
    out: Dict[str, Any] = {
        "message": str(raw.get("message") or DEFAULT_MESSAGE),
        "starts_at": raw.get("starts_at"),
        "ends_at": raw.get("ends_at"),
        "read_only": bool(raw.get("read_only")),
    }
    if start and now < start:
        out.update(status="scheduled", active=False,
                   starts_in_min=max(1, round((start - now) / 60)))
        return out
    out.update(status="maintenance", active=True)
    if end and now < end:
        out["retry_after_sec"] = max(30, int(end - now))
    else:
        out["retry_after_sec"] = _FALLBACK_RETRY_SEC
        if end:
            out["overrunning"] = True
    return out


def describe(st: Dict[str, Any]) -> str:
    """One sentence for a person: what is happening and when it ends."""
    if st.get("status") == "ok":
        return "BrainKB is operating normally."
    msg = st.get("message") or DEFAULT_MESSAGE
    if st["status"] == "scheduled":
        scope = "writes (ingest, edits) will be paused" if st.get("read_only") \
            else "BrainKB will be unavailable"
        until = f" until {st['ends_at']}" if st.get("ends_at") else ""
        return f"Scheduled maintenance: {msg} From {st['starts_at']}{until}, {scope}."
    scope = " Reads still work; writes are paused." if st.get("read_only") else ""
    if st.get("overrunning"):
        when = f" It was expected to end at {st['ends_at']} and is taking longer than planned."
    elif st.get("ends_at"):
        when = f" Expected back by {st['ends_at']}."
    else:
        when = ""
    return f"{msg}{scope}{when}"


def refusal(st: Dict[str, Any], what: str = "This call") -> Dict[str, Any]:
    """The error a refused tool call returns: retryable, with the reason to relay."""
    return {
        "error": True,
        "status_code": 503,
        "retryable": True,
        "maintenance": True,
        "retry_after_sec": st.get("retry_after_sec", _FALLBACK_RETRY_SEC),
        "ends_at": st.get("ends_at"),
        "detail": f"{what} is unavailable during maintenance. {describe(st)}",
        "hint": ("Tell the user BrainKB is under maintenance and when it is expected "
                 "back; do not retry in a loop. brainkb_status() reports the current "
                 "state."),
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _main(argv: Optional[list] = None) -> int:
    p = argparse.ArgumentParser(
        prog="maintenance.py",
        description="Switch BrainKB MCP maintenance mode on/off without a restart.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--message", "-m", default="", help="shown to callers")
        sp.add_argument("--until", default="",
                        help="expected end: ISO-8601 or offset (45m, 2h)")
        sp.add_argument("--read-only", action="store_true",
                        help="keep reads working; refuse only writes")
        sp.add_argument("--by", default=os.getenv("USER", "cli"), help="who set it (logged)")

    common(sub.add_parser("on", help="start maintenance now"))
    sp = sub.add_parser("schedule", help="announce maintenance that starts later")
    sp.add_argument("--at", required=True, help="start: ISO-8601 or offset (2h, 1d)")
    common(sp)
    sub.add_parser("off", help="end maintenance")
    sub.add_parser("status", help="print the current state as JSON")
    a = p.parse_args(argv)

    try:
        if a.cmd == "on":
            st = set_state(a.message, None, a.until, a.read_only, a.by)
        elif a.cmd == "schedule":
            st = set_state(a.message, a.at, a.until, a.read_only, a.by)
        elif a.cmd == "off":
            print("maintenance ended" if clear() else "maintenance was not on")
            return 0
        else:
            st = status()
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps({**st, "file": state_path(), "summary": describe(st)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_main())
