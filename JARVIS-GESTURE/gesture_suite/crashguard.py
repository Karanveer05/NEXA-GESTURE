"""
crashguard.py - keep one bug from taking the whole application down.

Why it is needed: in PyQt6 an exception that escapes a slot (a button handler, a timer, a signal receiver) and
reaches the default sys.excepthook makes Qt call abort() - the program simply vanishes. Likewise an exception in a
background thread used to end only that thread silently (a frozen camera window with nothing logged), and a native
crash (segfault in a driver or model library) left no trace at all.

install() makes all of these survivable and visible:
  * sys.excepthook / threading.excepthook / sys.unraisablehook -> logged with the traceback, program continues
  * faulthandler writes the Python stack of every thread to crash.log if the interpreter itself dies
  * a rate limit stops one repeating error (e.g. a timer firing every second) from flooding the log
  * optional on_error callback (the UI can show a small notice)
"""
from __future__ import annotations

import faulthandler
import sys
import threading
import time
import traceback

from .app_config import DATA_DIR, get_logger

log = get_logger("crash")
CRASH_LOG = DATA_DIR / "crash.log"

_installed = False
_fault_file = None
_recent: dict[str, float] = {}
_callbacks: list = []
RATE_LIMIT_SECONDS = 5.0


def add_error_callback(fn) -> None:
    """fn(message: str) is called (from any thread) when an unexpected error was caught."""
    if fn not in _callbacks:
        _callbacks.append(fn)


def _report(kind: str, exc_type, exc, tb) -> None:
    if exc_type is not None and issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
        return
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    key = f"{kind}:{exc_type.__name__ if exc_type else '?'}:{str(exc)[:80]}"
    now = time.monotonic()
    if now - _recent.get(key, -1e9) < RATE_LIMIT_SECONDS:
        return                                              # the same error just happened: do not flood
    _recent[key] = now
    if len(_recent) > 200:                                   # keep the table small
        for k in sorted(_recent, key=_recent.get)[:100]:
            _recent.pop(k, None)
    log.error("Unhandled error caught (%s) - the program keeps running:\n%s", kind, text)
    for fn in list(_callbacks):
        try:
            fn(f"{exc_type.__name__ if exc_type else 'Error'}: {exc}")
        except Exception:
            pass


def _excepthook(exc_type, exc, tb):
    _report("main thread / Qt slot", exc_type, exc, tb)


def _thread_hook(args):
    _report(f"thread {getattr(args.thread, 'name', '?')}", args.exc_type, args.exc_value, args.exc_traceback)


def _unraisable_hook(unraisable):
    exc_type = type(unraisable.exc_value) if unraisable.exc_value is not None else None
    if exc_type is not None:
        _report("unraisable", exc_type, unraisable.exc_value, unraisable.exc_traceback)


def install() -> bool:
    """Idempotent. Returns True the first time it actually installs."""
    global _installed, _fault_file
    if _installed:
        return False
    sys.excepthook = _excepthook
    threading.excepthook = _thread_hook
    sys.unraisablehook = _unraisable_hook
    try:
        _fault_file = open(CRASH_LOG, "a", encoding="utf-8")
        _fault_file.write(f"\n--- session started {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        _fault_file.flush()
        faulthandler.enable(file=_fault_file, all_threads=True)
    except Exception as e:                                   # read-only folder etc.: hooks still work
        log.warning("faulthandler could not be enabled: %s", e)
    _installed = True
    log.info("Crash guard installed")
    return True


def uninstall() -> None:
    """For tests: restore the default hooks."""
    global _installed
    sys.excepthook = sys.__excepthook__
    threading.excepthook = threading.__excepthook__
    sys.unraisablehook = sys.__unraisablehook__
    try:
        faulthandler.disable()
    except Exception:
        pass
    _installed = False
    _recent.clear()
    _callbacks.clear()
