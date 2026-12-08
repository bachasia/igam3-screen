# Proxmox VE data for the iGam3 3.5" screen: the node name, the running VMs and containers and the storage pool.
# Read from the local Proxmox files and the qm/pct/zpool commands: no API call, no extra Python library, no root API token.
# Every function is safe on a machine that is not Proxmox: available() is False and the rest returns empty values.

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

PVE = Path("/etc/pve")
TTL = 5.0  # seconds: the screen refreshes every 3 s, qm/pct/zpool do not need to run that often
_cache = {}
_lock = threading.Lock()


def available():
    """True on a Proxmox VE host (the /etc/pve cluster filesystem is mounted)"""
    return PVE.is_dir()


def _cached(key, compute):
    now = time.monotonic()
    with _lock:
        item = _cache.get(key)
        if item and now - item[0] < TTL:
            return item[1]
    try:
        value = compute()
    except Exception:
        value = None
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value


def _run(*cmd, timeout=3):
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def node_name():
    """Name of this Proxmox node: the host name Proxmox itself uses"""
    return _cached("node", lambda: os.uname().nodename) or "proxmox"


def _guests(kind):
    """(running, total) of the VMs ("qm") or containers ("pct"), cached for a few seconds"""

    def compute():
        configs = PVE / ("qemu-server" if kind == "qm" else "lxc")
        try:
            total = len(list(configs.glob("*.conf")))
        except OSError:
            total = 0
        listed = [line.split() for line in _run(kind, "list").splitlines()[1:]]
        listed = [parts for parts in listed if len(parts) > 1]
        running = 0
        for parts in listed:
            # qm list: VMID NAME STATUS ...   |   pct list: VMID STATUS LOCK NAME
            status = parts[2] if kind == "qm" and len(parts) > 2 else parts[1]
            if status.strip().lower() == "running":
                running += 1
        # qm/pct list gives the guests of this node (the cluster configs in /etc/pve cover every node)
        return running, len(listed) if listed else max(total, running)

    return _cached(kind, compute) or (0, 0)


def vms():
    return _guests("qm")


def containers():
    return _guests("pct")


def _ratio(pair):
    running, total = pair
    return f"{running}/{total}"


def vms_text():
    return _ratio(vms())


def containers_text():
    return _ratio(containers())


def storage():
    """The pool that holds the guests: {'name', 'used', 'total', 'percent', 'kind'}.
    A ZFS pool (rpool or the first one) when Proxmox uses ZFS, else the root filesystem of the node."""

    def compute():
        output = _run("zpool", "list", "-Hp", "-o", "name,size,alloc,capacity")
        rows = [line.split() for line in output.splitlines() if len(line.split()) >= 4]
        for row in [r for r in rows if r[0] == "rpool"] + rows:
            name, size, alloc, capacity = row[:4]
            try:
                return {"name": name, "used": int(alloc), "total": int(size),
                        "percent": float(capacity.rstrip("%")), "kind": "zfs"}
            except ValueError:
                continue  # degraded/faulted pool: its capacity is "-", use the next one
        # Default Proxmox install: LVM thin pool "data" in the volume group "pve"
        for line in _run("lvs", "--noheadings", "--units", "b", "--nosuffix", "-o",
                         "lv_name,vg_name,lv_size,data_percent").splitlines():
            parts = line.split()
            if len(parts) < 4 or parts[3] in ("", "-"):
                continue
            try:
                total, percent = int(float(parts[2])), float(parts[3])
            except ValueError:
                continue
            return {"name": f"{parts[1]}/{parts[0]}", "used": int(total * percent / 100),
                    "total": total, "percent": percent, "kind": "lvm"}
        usage = shutil.disk_usage("/")
        return {"name": "root", "used": usage.used, "total": usage.total,
                "percent": usage.used * 100 / usage.total if usage.total else 0.0, "kind": "fs"}

    return _cached("storage", compute)


def _gib(n_bytes):
    gib = n_bytes / 1024**3
    return f"{gib:.1f}" if gib < 100 else f"{gib:.0f}"


def storage_text():
    data = storage()
    if not data:
        return "-"
    return f"{_gib(data['used'])} / {_gib(data['total'])} GB"


def storage_percent():
    data = storage()
    return float(data["percent"]) if data else 0.0


def storage_name():
    """Name of the guest storage pool, empty when the gauge has to use the root filesystem"""
    data = storage()
    return data["name"] if data and data["kind"] != "fs" else ""


def summary():
    """Everything the dashboard and the CLI show about the node, in one call"""
    return {
        "node": node_name(),
        "vms": vms(),
        "containers": containers(),
        "storage": storage(),
    }
