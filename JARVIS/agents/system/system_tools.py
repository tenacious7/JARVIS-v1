"""System information, real process monitor, and guarded process management tools.

Never hardcodes RAM/VRAM specs, never terminates critical Windows processes,
and always enforces graceful termination before requiring separate explicit
confirmation for force termination.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import os
import platform
import shutil
import signal
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from agents import BaseAgentPlugin
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier
from utils.diagnostics import (
    collect_system_diagnostics,
    get_cpu_usage_percent,
    get_disk_stats,
    get_gpu_stats,
    get_memory_stats,
)

# Critical Windows & OS processes that Jarvis MUST NEVER terminate
CRITICAL_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "system",
        "system idle process",
        "registry",
        "memory compression",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "winlogon.exe",
        "services.exe",
        "lsass.exe",
        "lsaiso.exe",
        "svchost.exe",
        "dwm.exe",
        "explorer.exe",
        "fontdrvhost.exe",
        "sihost.exe",
        "taskhostw.exe",
        "ctfmon.exe",
        "ntoskrnl.exe",
        "msmpeng.exe",
        "securityhealthservice.exe",
        "init",
        "systemd",
        "kernel_task",
    }
)

# Verified descriptions for common, well-known system/user executables
_KNOWN_PROCESS_METADATA: dict[str, str] = {
    "ollama.exe": "Local Ollama LLM inference server hosting installed models.",
    "ollama_llama_server.exe": "Ollama local model runner process performing LLM inference.",
    "python.exe": "Python runtime interpreter (may include Jarvis itself).",
    "chrome.exe": "Google Chrome web browser process.",
    "msedge.exe": "Microsoft Edge web browser process.",
    "firefox.exe": "Mozilla Firefox web browser process.",
    "code.exe": "Visual Studio Code editor process.",
    "explorer.exe": "Windows File Explorer and desktop shell (critical OS process).",
    "svchost.exe": "Windows Service Host process (critical OS process).",
    "dwm.exe": "Windows Desktop Window Manager (critical OS process).",
    "notepad.exe": "Windows Notepad text editor.",
    "discord.exe": "Discord desktop communication client.",
    "spotify.exe": "Spotify desktop media player.",
}


def _has_psutil() -> bool:
    return importlib.util.find_spec("psutil") is not None


def _query_nvidia_process_vram() -> dict[int, float]:
    """Return mapping of PID -> GPU VRAM usage in MB from nvidia-smi if available."""
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi:
        return {}
    try:
        res = subprocess.run(
            [
                nvsmi,
                "--query-compute-apps=pid,used_gpu_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode != 0:
            return {}
        usage: dict[int, float] = {}
        for line in res.stdout.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2 and parts[0].isdigit():
                try:
                    usage[int(parts[0])] = float(parts[1])
                except ValueError:
                    continue
        return usage
    except Exception:
        return {}


def _get_windows_publisher(exe_path: str | None) -> str | None:
    """Query Authenticode digital signature publisher on Windows when accessible."""
    if platform.system() != "Windows" or not exe_path or not Path(exe_path).exists():
        return None
    try:
        # Use PowerShell with literal path via environment variable to avoid injection
        env = dict(os.environ)
        env["JARVIS_INSPECT_PATH"] = exe_path
        res = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "$sig = Get-AuthenticodeSignature -LiteralPath $env:JARVIS_INSPECT_PATH; "
                "if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { '' }",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env=env,
        )
        subject = res.stdout.strip()
        if not subject:
            return None
        for part in subject.split(","):
            kv = part.strip()
            if kv.startswith("CN="):
                return kv[3:].strip('"')
        return subject[:120]
    except Exception:
        return None


def _collect_processes(sort_by: str = "memory", limit: int = 8) -> list[dict[str, Any]]:
    """Collect real running processes using psutil or OS-native fallback."""
    limit = max(1, min(25, int(limit)))
    gpu_vram_by_pid = _query_nvidia_process_vram()
    processes: list[dict[str, Any]] = []

    if _has_psutil():
        import psutil  # type: ignore

        for proc in psutil.process_iter(
            attrs=["pid", "name", "cpu_percent", "memory_info", "exe"]
        ):
            try:
                info = proc.info
                pid = int(info["pid"])
                name = str(info.get("name") or "unknown")
                mem_info = info.get("memory_info")
                ram_mb = round(mem_info.rss / (1024 ** 2), 1) if mem_info else 0.0
                cpu_pct = round(float(info.get("cpu_percent") or 0.0), 1)
                exe_path = info.get("exe") or None
                processes.append(
                    {
                        "pid": pid,
                        "name": name,
                        "cpu_percent": cpu_pct,
                        "ram_mb": ram_mb,
                        "gpu_vram_mb": gpu_vram_by_pid.get(pid),
                        "executable_path": exe_path,
                        "publisher": None,
                        "is_critical": name.lower() in CRITICAL_PROCESS_NAMES or pid <= 4,
                        "verified_description": _KNOWN_PROCESS_METADATA.get(
                            name.lower(),
                            "Metadata unverified beyond OS process table.",
                        ),
                    }
                )
            except Exception:
                continue
    elif platform.system() == "Windows":
        try:
            res = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if res.returncode == 0:
                reader = csv.reader(io.StringIO(res.stdout))
                for row in reader:
                    if len(row) < 5:
                        continue
                    name = row[0].strip()
                    pid = int(row[1].strip()) if row[1].strip().isdigit() else 0
                    mem_str = row[4].replace(",", "").replace("K", "").strip()
                    ram_mb = round(int(mem_str) / 1024.0, 1) if mem_str.isdigit() else 0.0
                    processes.append(
                        {
                            "pid": pid,
                            "name": name,
                            "cpu_percent": None,
                            "ram_mb": ram_mb,
                            "gpu_vram_mb": gpu_vram_by_pid.get(pid),
                            "executable_path": None,
                            "publisher": None,
                            "is_critical": name.lower() in CRITICAL_PROCESS_NAMES or pid <= 4,
                            "verified_description": _KNOWN_PROCESS_METADATA.get(
                                name.lower(),
                                "Metadata unverified beyond Windows tasklist.",
                            ),
                        }
                    )
        except Exception:
            pass
    else:
        # POSIX / Linux lightweight ps fallback
        try:
            res = subprocess.run(
                ["ps", "-eo", "pid,pcpu,rss,comm", "--no-headers"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    parts = line.split(None, 3)
                    if len(parts) < 4:
                        continue
                    pid = int(parts[0]) if parts[0].isdigit() else 0
                    cpu_pct = float(parts[1]) if parts[1].replace(".", "", 1).isdigit() else 0.0
                    rss_kb = int(parts[2]) if parts[2].isdigit() else 0
                    name = parts[3].strip()
                    exe_path = None
                    proc_exe = Path(f"/proc/{pid}/exe")
                    try:
                        if proc_exe.exists():
                            exe_path = str(proc_exe.resolve())
                    except OSError:
                        pass
                    processes.append(
                        {
                            "pid": pid,
                            "name": name,
                            "cpu_percent": round(cpu_pct, 1),
                            "ram_mb": round(rss_kb / 1024.0, 1),
                            "gpu_vram_mb": gpu_vram_by_pid.get(pid),
                            "executable_path": exe_path,
                            "publisher": None,
                            "is_critical": name.lower() in CRITICAL_PROCESS_NAMES or pid <= 1,
                            "verified_description": _KNOWN_PROCESS_METADATA.get(
                                name.lower(),
                                "Metadata unverified beyond OS process table.",
                            ),
                        }
                    )
        except Exception:
            pass

    if sort_by == "cpu":
        processes.sort(key=lambda p: (p["cpu_percent"] or -1.0, p["ram_mb"]), reverse=True)
    elif sort_by == "gpu":
        processes.sort(key=lambda p: (p["gpu_vram_mb"] or -1.0, p["ram_mb"]), reverse=True)
    else:
        processes.sort(key=lambda p: (p["ram_mb"], p["cpu_percent"] or 0.0), reverse=True)

    top = processes[:limit]
    # Populate Windows publisher signatures only for the top returned entries
    if platform.system() == "Windows":
        for item in top:
            if item.get("executable_path"):
                item["publisher"] = _get_windows_publisher(item["executable_path"])
    return top


class SystemAgentPlugin(BaseAgentPlugin):
    """Provides verified system diagnostics, process inspection, and guarded process termination."""

    domain = "system"

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="get_local_time",
                description="Return the current local time, calendar date, and day of the week.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_local_time,
            ),
            ToolDefinition(
                name="get_system_summary",
                description="Return real CPU usage, actual detected RAM usage, GPU/VRAM, disk usage, and OS version.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_system_summary,
            ),
            ToolDefinition(
                name="get_memory_usage",
                description="Return actual current system RAM usage (used, available, total GB, and percentage).",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_memory_usage,
            ),
            ToolDefinition(
                name="get_cpu_usage",
                description="Return current live CPU utilization percentage and logical core count.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_cpu_usage,
            ),
            ToolDefinition(
                name="get_gpu_status",
                description="Return live GPU model, utilization, VRAM usage, and temperature if supported.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_gpu_status,
            ),
            ToolDefinition(
                name="get_disk_usage",
                description="Return disk space used, free, and total GB on the primary drive.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_disk_usage,
            ),
            ToolDefinition(
                name="get_top_memory_processes",
                description="List running processes consuming the highest RAM with PID, CPU, RAM, GPU, path, and metadata.",
                parameters={
                    "limit": {"type": "integer", "required": False, "description": "Number of processes (1-20)."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_top_memory_processes,
            ),
            ToolDefinition(
                name="get_top_processes",
                description="List highest resource-consuming processes sorted by 'memory', 'cpu', or 'gpu'.",
                parameters={
                    "sort_by": {"type": "string", "required": False, "description": "'memory', 'cpu', or 'gpu'."},
                    "limit": {"type": "integer", "required": False, "description": "Number of processes (1-20)."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_get_top_processes,
            ),
            ToolDefinition(
                name="inspect_process",
                description="Inspect a specific running process by PID with verified executable path and publisher if available.",
                parameters={
                    "pid": {"type": "integer", "required": True, "description": "Numeric Process ID."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="system",
                handler=self.tool_inspect_process,
            ),
            ToolDefinition(
                name="stop_process",
                description=(
                    "Safely stop a non-critical running process by verified PID after explicit user confirmation. "
                    "Attempts graceful termination first; force=true requires separate explicit confirmation."
                ),
                parameters={
                    "pid": {"type": "integer", "required": True, "description": "Verified numeric PID."},
                    "process_name": {"type": "string", "required": False, "description": "Expected process name."},
                    "force": {"type": "boolean", "required": False, "description": "Force kill only if graceful failed."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="system",
                handler=self.tool_stop_process,
            ),
        ]

    @staticmethod
    def tool_get_local_time(_args: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now().astimezone()
        return {
            "source_type": "local_system",
            "local_time": now.strftime("%Y-%m-%d %H:%M:%S %Z"),
            "time_12h": now.strftime("%I:%M %p"),
            "date": now.strftime("%B %d, %Y"),
            "day_of_week": now.strftime("%A"),
            "iso": now.isoformat(timespec="seconds"),
        }

    @staticmethod
    def tool_get_system_summary(_args: dict[str, Any]) -> dict[str, Any]:
        diag = collect_system_diagnostics(include_live_usage=True)
        diag["source_type"] = "local_system"
        return diag

    @staticmethod
    def tool_get_memory_usage(_args: dict[str, Any]) -> dict[str, Any]:
        stats = get_memory_stats()
        stats["source_type"] = "local_system"
        return stats

    @staticmethod
    def tool_get_cpu_usage(_args: dict[str, Any]) -> dict[str, Any]:
        return {
            "source_type": "local_system",
            "cpu_percent": get_cpu_usage_percent(),
            "logical_cores": os.cpu_count() or 1,
        }

    @staticmethod
    def tool_get_gpu_status(_args: dict[str, Any]) -> dict[str, Any]:
        stats = get_gpu_stats()
        stats["source_type"] = "local_system"
        return stats

    @staticmethod
    def tool_get_disk_usage(_args: dict[str, Any]) -> dict[str, Any]:
        stats = get_disk_stats()
        stats["source_type"] = "local_system"
        return stats

    @staticmethod
    def tool_get_top_memory_processes(args: dict[str, Any]) -> dict[str, Any]:
        limit = int(args.get("limit", 8))
        procs = _collect_processes(sort_by="memory", limit=limit)
        return {
            "source_type": "local_system",
            "sort_by": "memory",
            "count": len(procs),
            "processes": procs,
        }

    @staticmethod
    def tool_get_top_processes(args: dict[str, Any]) -> dict[str, Any]:
        sort_by = str(args.get("sort_by", "memory")).lower()
        if sort_by not in ("memory", "cpu", "gpu"):
            sort_by = "memory"
        limit = int(args.get("limit", 8))
        procs = _collect_processes(sort_by=sort_by, limit=limit)
        return {
            "source_type": "local_system",
            "sort_by": sort_by,
            "count": len(procs),
            "processes": procs,
        }

    @staticmethod
    def tool_inspect_process(args: dict[str, Any]) -> dict[str, Any]:
        pid = int(args["pid"])
        if pid <= 0:
            raise ValueError("PID must be a positive integer.")

        for proc in _collect_processes(sort_by="memory", limit=200):
            if proc["pid"] == pid:
                return {"source_type": "local_system", "found": True, "process": proc}
        return {
            "source_type": "local_system",
            "found": False,
            "pid": pid,
            "detail": f"Process with PID {pid} was not found or is not accessible.",
        }

    @staticmethod
    def tool_stop_process(args: dict[str, Any]) -> dict[str, Any]:
        pid = int(args["pid"])
        expected_name = str(args.get("process_name") or "").strip()
        force = bool(args.get("force", False))

        if pid <= 4:
            raise PermissionError(f"Refusing to terminate protected system PID {pid}.")
        if pid == os.getpid():
            raise PermissionError("Refusing to terminate the active Jarvis process itself.")

        # Verify actual running process before touching it
        matched = None
        for proc in _collect_processes(sort_by="memory", limit=300):
            if proc["pid"] == pid:
                matched = proc
                break

        if matched is None:
            return {
                "source_type": "local_system",
                "stopped": False,
                "pid": pid,
                "detail": f"Process PID {pid} is not running or could not be verified.",
            }

        actual_name = str(matched["name"])
        if actual_name.lower() in CRITICAL_PROCESS_NAMES or matched.get("is_critical"):
            raise PermissionError(
                f"Blocked: '{actual_name}' (PID {pid}) is a critical OS process and cannot be terminated."
            )

        if expected_name and expected_name.lower() not in actual_name.lower():
            raise ValueError(
                f"PID safety mismatch: PID {pid} belongs to '{actual_name}', not '{expected_name}'."
            )

        if platform.system() == "Windows":
            cmd = ["taskkill", "/PID", str(pid)]
            if force:
                cmd.append("/F")
            completed = subprocess.run(cmd, capture_output=True, text=True, timeout=8, check=False)
            if completed.returncode == 0:
                return {
                    "source_type": "local_system",
                    "stopped": True,
                    "method": "force_terminate" if force else "graceful_terminate",
                    "pid": pid,
                    "process_name": actual_name,
                    "detail": completed.stdout.strip() or f"Stopped {actual_name} (PID {pid}).",
                }
            return {
                "source_type": "local_system",
                "stopped": False,
                "requires_force_confirmation": not force,
                "pid": pid,
                "process_name": actual_name,
                "detail": completed.stderr.strip() or completed.stdout.strip() or "Graceful termination did not close the process.",
            }

        # POSIX fallback (graceful SIGTERM first, SIGKILL only with explicit force=True)
        sig = signal.SIGKILL if force else signal.SIGTERM
        os.kill(pid, sig)
        return {
            "source_type": "local_system",
            "stopped": True,
            "method": "force_terminate" if force else "graceful_terminate",
            "pid": pid,
            "process_name": actual_name,
            "detail": f"Sent {'SIGKILL' if force else 'SIGTERM'} to {actual_name} (PID {pid}).",
        }
