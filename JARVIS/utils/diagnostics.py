"""Real-time, lightweight host diagnostics (CPU, actual RAM, GPU/VRAM, Disk, OS).

Detects actual system memory dynamically — never hardcodes RAM/VRAM specs.
Uses optional `psutil` when installed and falls back cleanly to OS-native
interfaces (`ctypes` on Windows, `/proc` on Linux, `nvidia-smi` for NVIDIA GPUs).
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import shutil
import subprocess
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


def _has_psutil() -> bool:
    return importlib.util.find_spec("psutil") is not None


def get_memory_stats() -> dict[str, Any]:
    """Detect real system RAM (total, used, available, percent) dynamically."""
    if _has_psutil():
        try:
            import psutil  # type: ignore

            vm = psutil.virtual_memory()
            return {
                "total_gb": round(vm.total / (1024 ** 3), 2),
                "used_gb": round(vm.used / (1024 ** 3), 2),
                "available_gb": round(vm.available / (1024 ** 3), 2),
                "percent": round(float(vm.percent), 1),
                "source": "psutil",
            }
        except Exception:
            pass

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
                total = mem_status.ullTotalPhys
                avail = mem_status.ullAvailPhys
                used = max(0, total - avail)
                pct = round((used / total) * 100.0, 1) if total > 0 else 0.0
                return {
                    "total_gb": round(total / (1024 ** 3), 2),
                    "used_gb": round(used / (1024 ** 3), 2),
                    "available_gb": round(avail / (1024 ** 3), 2),
                    "percent": pct,
                    "source": "windows_kernel32",
                }
        except Exception:
            pass
    elif system == "Linux":
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            try:
                values: dict[str, int] = {}
                for line in meminfo.read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].endswith(":"):
                        values[parts[0][:-1]] = int(parts[1])
                total_kb = values.get("MemTotal", 0)
                avail_kb = values.get("MemAvailable", values.get("MemFree", 0))
                used_kb = max(0, total_kb - avail_kb)
                pct = round((used_kb / total_kb) * 100.0, 1) if total_kb > 0 else 0.0
                return {
                    "total_gb": round(total_kb / (1024 ** 2), 2),
                    "used_gb": round(used_kb / (1024 ** 2), 2),
                    "available_gb": round(avail_kb / (1024 ** 2), 2),
                    "percent": pct,
                    "source": "proc_meminfo",
                }
            except Exception:
                pass

    return {
        "total_gb": None,
        "used_gb": None,
        "available_gb": None,
        "percent": None,
        "source": "unavailable",
    }


def get_total_ram_gb() -> float | None:
    """Return actual total system RAM in GB."""
    return get_memory_stats().get("total_gb")


def get_cpu_usage_percent() -> float | None:
    """Return real CPU utilization percentage without blocking heavily."""
    if _has_psutil():
        try:
            import psutil  # type: ignore

            return round(float(psutil.cpu_percent(interval=0.1)), 1)
        except Exception:
            pass

    system = platform.system()
    if system == "Linux":
        stat_path = Path("/proc/stat")
        if stat_path.exists():
            try:
                def _read_cpu() -> tuple[int, int]:
                    first = stat_path.read_text(encoding="utf-8").splitlines()[0]
                    nums = [int(x) for x in first.split()[1:8]]
                    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
                    return sum(nums), idle

                t1, i1 = _read_cpu()
                time.sleep(0.08)
                t2, i2 = _read_cpu()
                dt = t2 - t1
                di = i2 - i1
                if dt > 0:
                    return round(((dt - di) / dt) * 100.0, 1)
            except Exception:
                pass
    elif system == "Windows":
        try:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return round(float(res.stdout.strip()), 1)
        except Exception:
            pass
    return None


def get_gpu_stats() -> dict[str, Any]:
    """Query real NVIDIA GPU & VRAM telemetry via nvidia-smi if available."""
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi:
        return {
            "available": False,
            "name": None,
            "utilization_percent": None,
            "vram_used_mb": None,
            "vram_total_mb": None,
            "vram_percent": None,
            "temperature_c": None,
            "detail": "nvidia-smi not detected on this system.",
        }

    try:
        completed = subprocess.run(
            [
                nvsmi,
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if completed.returncode != 0 or not completed.stdout.strip():
            return {
                "available": False,
                "name": None,
                "utilization_percent": None,
                "vram_used_mb": None,
                "vram_total_mb": None,
                "vram_percent": None,
                "temperature_c": None,
                "detail": completed.stderr.strip() or "nvidia-smi returned no GPU metrics.",
            }

        first_line = completed.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        name = parts[0] if len(parts) > 0 else "NVIDIA GPU"
        util = float(parts[1]) if len(parts) > 1 and parts[1].replace(".", "", 1).isdigit() else None
        used_mb = float(parts[2]) if len(parts) > 2 and parts[2].replace(".", "", 1).isdigit() else None
        total_mb = float(parts[3]) if len(parts) > 3 and parts[3].replace(".", "", 1).isdigit() else None
        temp_c = float(parts[4]) if len(parts) > 4 and parts[4].replace(".", "", 1).isdigit() else None
        vram_pct = (
            round((used_mb / total_mb) * 100.0, 1)
            if used_mb is not None and total_mb and total_mb > 0
            else None
        )
        return {
            "available": True,
            "name": name,
            "utilization_percent": util,
            "vram_used_mb": used_mb,
            "vram_total_mb": total_mb,
            "vram_percent": vram_pct,
            "temperature_c": temp_c,
            "detail": "Live nvidia-smi telemetry",
        }
    except Exception as exc:
        return {
            "available": False,
            "name": None,
            "utilization_percent": None,
            "vram_used_mb": None,
            "vram_total_mb": None,
            "vram_percent": None,
            "temperature_c": None,
            "detail": f"GPU query failed: {exc}",
        }


def get_disk_stats(path: str | None = None) -> dict[str, Any]:
    """Return real disk usage statistics for the system drive or project root."""
    target = path or (os.environ.get("SystemDrive", "C:") + "\\" if platform.system() == "Windows" else "/")
    try:
        usage = shutil.disk_usage(target)
        pct = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
        return {
            "path": target,
            "total_gb": round(usage.total / (1024 ** 3), 2),
            "used_gb": round(usage.used / (1024 ** 3), 2),
            "free_gb": round(usage.free / (1024 ** 3), 2),
            "percent": pct,
        }
    except Exception as exc:
        return {"path": target, "error": str(exc)}


def collect_system_diagnostics(include_live_usage: bool = False) -> dict[str, Any]:
    """Collect real host diagnostics without hardcoding hardware specs."""
    mem = get_memory_stats()
    data: dict[str, Any] = {
        "os": platform.system(),
        "os_release": platform.release(),
        "os_version": platform.version(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
        "cpu_count": os.cpu_count() or 1,
        "total_ram_gb": mem.get("total_gb"),
        "memory": mem,
        "disk": get_disk_stats(),
    }
    if include_live_usage:
        data["cpu_percent"] = get_cpu_usage_percent()
        data["gpu"] = get_gpu_stats()
    return data
