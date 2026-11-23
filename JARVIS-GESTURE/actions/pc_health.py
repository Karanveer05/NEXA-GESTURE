"""
pc_health — one-call health check of this computer: CPU, memory, disk, battery, uptime, what is
using the most memory, and plain-language warnings. Works offline (psutil).
"""
from __future__ import annotations

import time

import psutil


def _gb(n: float) -> str:
    return f"{n / 1024 ** 3:.1f} GB"


def _uptime(seconds: float) -> str:
    d, rem = divmod(int(seconds), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return " ".join(x for x in (f"{d} d" if d else "", f"{h} h" if h else "", f"{m} min" if (m or not (d or h)) else "") if x)


def snapshot() -> dict:
    """Everything measured in one place (also the seam for tests)."""
    root = "C:\\" if psutil.WINDOWS else "/"
    disk = psutil.disk_usage(root)
    mem = psutil.virtual_memory()
    bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    procs = []
    for pr in psutil.process_iter(["name", "memory_info"]):
        try:
            procs.append((pr.info["name"] or "?", pr.info["memory_info"].rss))
        except (psutil.Error, AttributeError):
            continue
    merged: dict[str, int] = {}
    for name, rss in procs:                                  # one line per program (Chrome has dozens of processes)
        merged[name] = merged.get(name, 0) + rss
    top = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:3]
    return {
        "cpu": psutil.cpu_percent(interval=0.6),
        "cores": psutil.cpu_count(logical=True),
        "ram_percent": mem.percent, "ram_used": mem.used, "ram_total": mem.total,
        "disk_percent": disk.percent, "disk_free": disk.free, "disk_total": disk.total,
        "battery": None if bat is None else {"percent": bat.percent, "plugged": bool(bat.power_plugged)},
        "uptime": time.time() - psutil.boot_time(),
        "top": top,
    }


def pc_health(parameters: dict = None, player=None, **_) -> str:
    try:
        s = snapshot()
    except Exception as e:
        return f"I couldn't read the system information: {type(e).__name__}: {e}"
    lines = [
        f"CPU {s['cpu']:.0f}% busy ({s['cores']} threads).",
        f"Memory {s['ram_percent']:.0f}% used ({_gb(s['ram_used'])} of {_gb(s['ram_total'])}).",
        f"Disk {s['disk_percent']:.0f}% full — {_gb(s['disk_free'])} free of {_gb(s['disk_total'])}.",
    ]
    bat = s["battery"]
    if bat:
        lines.append(f"Battery {bat['percent']:.0f}%" + (", charging." if bat["plugged"] else ", on battery."))
    lines.append(f"Up for {_uptime(s['uptime'])}.")
    if s["top"]:
        lines.append("Using the most memory: " + ", ".join(f"{n} ({_gb(r)})" for n, r in s["top"]) + ".")
    warns = []
    if s["cpu"] > 90:
        warns.append("the CPU is very busy")
    if s["ram_percent"] > 85:
        warns.append("memory is almost full — close some programs")
    if s["disk_percent"] > 90:
        warns.append("the disk is nearly full — free up some space")
    if bat and bat["percent"] < 20 and not bat["plugged"]:
        warns.append("the battery is low — plug in the charger")
    if s["uptime"] > 14 * 86400:
        warns.append("it has not been restarted for over two weeks — a restart would help")
    lines.append(("Heads-up: " + "; ".join(warns) + ".") if warns else "Everything looks healthy.")
    return " ".join(lines)


TOOL = {
    "name": "pc_health",
    "description": (
        "A quick health check of this computer in one call: CPU, memory, disk space, battery, uptime, the "
        "programs using the most memory, and warnings. Use for 'how is my PC doing', 'is my computer "
        "slow', 'PC health', 'system status', 'how much disk space is left'. To stop a program use "
        "process_manager."
    ),
    "parameters": {"type": "OBJECT", "properties": {}, "required": []},
    "handler": pc_health,
}
