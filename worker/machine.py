"""Décrit la machine qui fait tourner l'IA : système, mémoire, carte graphique.

Sert à conseiller un modèle adapté et à afficher l'état du PC dans l'appli.
Aucune dépendance externe.
"""
from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=8).stdout.strip()
    except Exception:
        return ""


def ram_gb() -> float | None:
    system = platform.system()
    try:
        if system == "Windows":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))  # type: ignore[attr-defined]
            return round(st.ullTotalPhys / 1024 ** 3, 1)
        if system == "Darwin":
            return round(int(_run(["sysctl", "-n", "hw.memsize"]) or 0) / 1024 ** 3, 1) or None
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal"):
                    return round(int(line.split()[1]) / 1024 ** 2, 1)
    except Exception:
        return None
    return None


def gpu() -> dict:
    """{'name': ..., 'vram_gb': ...} pour une carte NVIDIA, ou la puce Apple."""
    if shutil.which("nvidia-smi"):
        out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        if out:
            name, mem = (out.splitlines()[0].split(",") + ["0"])[:2]
            return {"name": name.strip(), "vram_gb": round(float(mem.strip() or 0) / 1024, 1), "kind": "nvidia"}
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or "Apple Silicon"
        return {"name": chip, "vram_gb": None, "kind": "apple"}
    return {"name": None, "vram_gb": None, "kind": None}


def describe() -> dict:
    g = gpu()
    return {
        "host": platform.node()[:40],
        "os": f"{platform.system()} {platform.release()}",
        "cpu": (platform.processor() or platform.machine())[:60],
        "cores": os.cpu_count(),
        "ram_gb": ram_gb(),
        "gpu": g.get("name"),
        "vram_gb": g.get("vram_gb"),
        "apple": g.get("kind") == "apple",
    }
