"""Lightweight system diagnostics and initialization timing helpers.

Uses only Python standard library modules so startup remains fast and
memory-friendly on 6 GB RAM / 4 GB VRAM systems.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class StartupTimer:
    """Tracks phase-by-phase initialization durations in milliseconds."""

    started_at: float = field(default_factory=time.perf_counter)
    marks: dict[str, float] = field(default_factory=dict)

    def mark(self, stage: str) -> float:
        elapsed_ms = round((time.perf_counter() - self.started_at) * 1000.0, 2)
        self.marks[stage] = elapsed_ms
        return elapsed_ms

    def total_ms(self) -> float:
        return round((time.perf_counter() - self.started_at) * 1000.0, 2)


def get_total_ram_gb() -> float | None:
    """Return total system RAM in GB using OS-native stdlib interfaces."""
    system = platform.system()
    if system == "Windows":
        try:
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            mem_status = _MemoryStatusEx()
            mem_status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem_status)):
                return round(mem_status.ullTotalPhys / (1024 ** 3), 2)
        except Exception:
            return None
    elif system == "Linux":
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            try:
                for line in meminfo.read_text(encoding="utf-8").splitlines():
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return round(kb / (1024 ** 2), 2)
            except Exception:
                return None
    return None


def collect_system_diagnostics() -> dict[str, Any]:
    """Collect lightweight host diagnostics without spawning background daemons."""
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
        "cpu_count": os.cpu_count() or 1,
        "total_ram_gb": get_total_ram_gb(),
    }
