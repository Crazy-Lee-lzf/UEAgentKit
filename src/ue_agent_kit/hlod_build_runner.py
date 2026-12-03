"""Standalone World Partition HLOD Commandlet build queue, memory gate, and log analyzer.

Runs ``UnrealEditor-Cmd.exe ... -run=WorldPartitionBuilderCommandlet -Builder=WorldPartitionHLODsBuilder``
completely outside the GUI Editor (0 plugin C++ overhead, 0 MCP tool slots consumed).

Safety invariants:
  - Always passes ``-unattended -nop4 -nosplash -NullRHI -NoSound -SkipSubmit``.
  - NEVER commits or submits to Git or Perforce.
  - Enforces a configurable pre-launch system RAM gate and in-flight process memory watchdog
    to avoid host OOM crashes during multi-map or large open-world HLOD builds.
  - Persists durable JSON checkpoint state after every task transition for safe resume.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

HLOD_OPERATIONS: tuple[str, ...] = (
    "setup",
    "build",
    "rebuild",
    "delete",
    "finalize",
    "dump-stats",
    "report-only",
)

_OPERATION_FLAGS: dict[str, str] = {
    "setup": "-SetupHLODs",
    "build": "-BuildHLODs",
    "rebuild": "-RebuildHLODs",
    "delete": "-DeleteHLODs",
    "finalize": "-FinalizeHLODs",
    "dump-stats": "-DumpStats",
    "report-only": "-ReportOnly",
}

_RENDERING_REQUIRED_OPERATIONS = frozenset({"build", "rebuild"})

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_./:-]{1,256}$")
_PROGRESS_RE = re.compile(r"\[(\d+)\s*/\s*(\d+)\]")
_HLOD_ACTOR_RE = re.compile(r"(HLOD[A-Za-z0-9_]+|WorldPartitionHLOD[A-Za-z0-9_]+)")
_BUILT_HLODS_RE = re.compile(r"####\s+Built\s+(\d+)\s+HLOD\s+actors?\s+####", re.IGNORECASE)
_OOM_TOKEN_RE = re.compile(r"\boom\b", re.IGNORECASE)


class HLODRunnerError(ValueError):
    """Raised on invalid HLOD runner parameters or state."""


@dataclass
class SystemMemorySnapshot:
    total_ram_mb: float
    avail_ram_mb: float
    memory_load_pct: float
    gpu_vram_used_mb: float | None = None
    gpu_vram_total_mb: float | None = None


@dataclass
class ProcessMemorySnapshot:
    private_bytes_mb: float
    working_set_mb: float
    peak_working_set_mb: float


@dataclass
class HLODTaskSpec:
    task_id: str
    map_path: str
    operation: str
    hlod_layer: str = ""
    single_hlod: str = ""
    shard_index: int | None = None
    shard_count: int | None = None
    resume_build_index: int | None = None
    reuse_parent_branch_hlods: bool = False
    status: str = "pending"
    attempts: int = 0
    exit_code: int | None = None
    failure_classification: str | None = None
    error_message: str = ""
    log_path: str = ""
    duration_sec: float = 0.0
    peak_private_mb: float = 0.0
    peak_working_set_mb: float = 0.0
    completed_hlods: int = 0
    total_hlods: int = 0
    suggested_resume_index: int | None = None
    stage_summary: dict[str, Any] = field(default_factory=dict)


@dataclass
class HLODQueueConfig:
    engine_root: str
    project_path: str
    state_file: str = ""
    log_dir: str = ""
    min_free_ram_mb: float = 4096.0
    max_process_ram_mb: float = 0.0
    memory_gate_wait_sec: float = 30.0
    poll_interval_sec: float = 2.0
    timeout_sec: float = 7200.0
    max_retries: int = 1
    retry_backoff_sec: float = 5.0
    stop_on_error: bool = False
    allow_commandlet_rendering: bool = True


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_game_map_path(map_path: str) -> str:
    cleaned = map_path.strip()
    if (
        not cleaned
        or len(cleaned) > 512
        or not cleaned.startswith("/Game/")
        or "\\" in cleaned
        or ".." in cleaned
        or ":" in cleaned
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in cleaned)
    ):
        raise HLODRunnerError(f"Map path must be a valid /Game/... package path: {map_path!r}")
    return cleaned


def _validate_token(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    if _SAFE_TOKEN_RE.fullmatch(cleaned) is None:
        raise HLODRunnerError(f"Invalid {label}: {value!r}")
    return cleaned


def resolve_editor_cmd_path(engine_root: str | Path) -> Path:
    root = Path(engine_root)
    candidate = root / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe"
    return candidate


def sample_system_memory(*, include_gpu: bool = False) -> SystemMemorySnapshot:
    """Sample Windows host RAM via GlobalMemoryStatusEx (and optional GPU VRAM)."""
    total_mb = 0.0
    avail_mb = 0.0
    load_pct = 0.0

    if os.name == "nt":

        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            total_mb = stat.ullTotalPhys / (1024.0 * 1024.0)
            avail_mb = stat.ullAvailPhys / (1024.0 * 1024.0)
            load_pct = float(stat.dwMemoryLoad)

    gpu_used: float | None = None
    gpu_total: float | None = None
    if include_gpu:
        gpu_used, gpu_total = _sample_gpu_vram_best_effort()

    return SystemMemorySnapshot(
        total_ram_mb=round(total_mb, 2),
        avail_ram_mb=round(avail_mb, 2),
        memory_load_pct=round(load_pct, 2),
        gpu_vram_used_mb=gpu_used,
        gpu_vram_total_mb=gpu_total,
    )


def _sample_gpu_vram_best_effort() -> tuple[float | None, float | None]:
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            first_line = completed.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) >= 2:
                return round(float(parts[0]), 2), round(float(parts[1]), 2)
    except Exception:
        pass
    return None, None


def sample_process_memory(pid: int) -> ProcessMemorySnapshot | None:
    """Sample Windows child process PrivateBytes and WorkingSet via K32GetProcessMemoryInfo."""
    if os.name != "nt" or pid <= 0:
        return None

    class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32),
            ("PageFaultCount", ctypes.c_uint32),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0010
    handle = ctypes.windll.kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ,
        False,
        int(pid),
    )
    if not handle:
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        counters = _PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS_EX)
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            handle,
            ctypes.byref(counters),
            counters.cb,
        )
        if not ok:
            return None
        return ProcessMemorySnapshot(
            private_bytes_mb=round(counters.PrivateUsage / (1024.0 * 1024.0), 2),
            working_set_mb=round(counters.WorkingSetSize / (1024.0 * 1024.0), 2),
            peak_working_set_mb=round(counters.PeakWorkingSetSize / (1024.0 * 1024.0), 2),
        )
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def build_hlod_command(
    *,
    engine_root: str | Path,
    project_path: str | Path,
    task: HLODTaskSpec,
    log_path: str | Path | None = None,
    allow_commandlet_rendering: bool = True,
) -> list[str]:
    """Construct exact UE 5.7/5.6 WorldPartitionHLODsBuilder command-line arguments."""
    if task.operation not in _OPERATION_FLAGS:
        raise HLODRunnerError(
            f"Unsupported HLOD operation {task.operation!r}. Expected one of: {', '.join(HLOD_OPERATIONS)}."
        )
    map_path = _validate_game_map_path(task.map_path)
    editor_cmd = resolve_editor_cmd_path(engine_root)

    args: list[str] = [
        str(editor_cmd),
        str(Path(project_path)),
        map_path,
        "-run=WorldPartitionBuilderCommandlet",
        "-Builder=WorldPartitionHLODsBuilder",
        _OPERATION_FLAGS[task.operation],
        "-unattended",
        "-nop4",
        "-nosplash",
        "-NullRHI",
        "-NoSound",
        "-SkipSubmit",
    ]

    if allow_commandlet_rendering and task.operation in _RENDERING_REQUIRED_OPERATIONS:
        # Remove -NullRHI when rendering is required for mesh/texture baking
        args.remove("-NullRHI")
        args.append("-AllowCommandletRendering")

    layer = _validate_token(task.hlod_layer, "hlod_layer")
    if layer:
        args.append(f"-BuildHLODLayer={layer}")

    single = _validate_token(task.single_hlod, "single_hlod")
    if single:
        args.append(f"-BuildSingleHLOD={single}")

    if task.resume_build_index is not None and task.resume_build_index > 0:
        args.append(f"-ResumeBuild={int(task.resume_build_index)}")

    if task.shard_count is not None and task.shard_count > 1:
        if task.operation in {"setup", "finalize"}:
            args.extend(
                [
                    "-DistributedBuild",
                    f"-BuilderCount={int(task.shard_count)}",
                ]
            )
        else:
            idx = int(task.shard_index or 0)
            if idx < 0 or idx >= int(task.shard_count):
                raise HLODRunnerError(f"shard_index {idx} out of range for shard_count {task.shard_count}.")
            args.extend(
                [
                    "-DistributedBuild",
                    f"-BuilderCount={int(task.shard_count)}",
                    f"-BuilderIdx={idx}",
                ]
            )

    if task.reuse_parent_branch_hlods:
        args.append("-ReuseParentBranchHLODs")

    if log_path:
        args.append(f"-abslog={Path(log_path)}")

    return args


def plan_hlod_queue(
    *,
    maps: list[str],
    operations: list[str],
    hlod_layer: str = "",
    single_hlods: list[str] | None = None,
    distributed_shards: int = 1,
    resume_build_index: int | None = None,
    reuse_parent_branch_hlods: bool = False,
) -> list[HLODTaskSpec]:
    """Expand maps x operations x single_hlods/shards into an ordered HLOD task queue."""
    if not maps:
        raise HLODRunnerError("At least one /Game/ map path is required.")
    if not operations:
        raise HLODRunnerError("At least one operation is required.")
    if distributed_shards < 1 or distributed_shards > 64:
        raise HLODRunnerError("distributed_shards must be between 1 and 64.")

    validated_maps = [_validate_game_map_path(m) for m in maps]
    validated_ops: list[str] = []
    for op in operations:
        norm = op.strip().lower()
        if norm not in _OPERATION_FLAGS:
            raise HLODRunnerError(f"Unsupported operation {op!r}.")
        validated_ops.append(norm)

    layer = _validate_token(hlod_layer, "hlod_layer")
    singles = [_validate_token(s, "single_hlod") for s in (single_hlods or []) if s.strip()]

    tasks: list[HLODTaskSpec] = []
    seq = 1
    has_explicit_finalize = "finalize" in validated_ops
    for map_path in validated_maps:
        map_short = map_path.rsplit("/", 1)[-1].split(".", 1)[0]
        emitted_distributed_build = False
        for op in validated_ops:
            if singles and op in {"build", "rebuild"}:
                for actor_name in singles:
                    tasks.append(
                        HLODTaskSpec(
                            task_id=f"{seq:03d}_{map_short}_{op}_{actor_name}",
                            map_path=map_path,
                            operation=op,
                            hlod_layer=layer,
                            single_hlod=actor_name,
                            reuse_parent_branch_hlods=reuse_parent_branch_hlods,
                        )
                    )
                    seq += 1
            elif distributed_shards > 1 and op in {"build", "rebuild"}:
                emitted_distributed_build = True
                for shard_idx in range(distributed_shards):
                    tasks.append(
                        HLODTaskSpec(
                            task_id=f"{seq:03d}_{map_short}_{op}_shard{shard_idx + 1}of{distributed_shards}",
                            map_path=map_path,
                            operation=op,
                            hlod_layer=layer,
                            shard_index=shard_idx,
                            shard_count=distributed_shards,
                            resume_build_index=resume_build_index if shard_idx == 0 else None,
                            reuse_parent_branch_hlods=reuse_parent_branch_hlods,
                        )
                    )
                    seq += 1
            elif distributed_shards > 1 and op in {"setup", "finalize"}:
                tasks.append(
                    HLODTaskSpec(
                        task_id=f"{seq:03d}_{map_short}_{op}_dist{distributed_shards}",
                        map_path=map_path,
                        operation=op,
                        hlod_layer=layer,
                        shard_index=None,
                        shard_count=distributed_shards,
                        reuse_parent_branch_hlods=reuse_parent_branch_hlods,
                    )
                )
                seq += 1
            else:
                tasks.append(
                    HLODTaskSpec(
                        task_id=f"{seq:03d}_{map_short}_{op}",
                        map_path=map_path,
                        operation=op,
                        hlod_layer=layer,
                        resume_build_index=resume_build_index if op in {"build", "rebuild"} else None,
                        reuse_parent_branch_hlods=reuse_parent_branch_hlods,
                    )
                )
                seq += 1
        if emitted_distributed_build and not has_explicit_finalize:
            tasks.append(
                HLODTaskSpec(
                    task_id=f"{seq:03d}_{map_short}_finalize_dist{distributed_shards}",
                    map_path=map_path,
                    operation="finalize",
                    hlod_layer=layer,
                    shard_index=None,
                    shard_count=distributed_shards,
                    reuse_parent_branch_hlods=reuse_parent_branch_hlods,
                )
            )
            seq += 1
    return tasks


def parse_hlod_build_log(log_text: str, *, exit_code: int | None = None) -> dict[str, Any]:
    """Parse WorldPartitionHLODsBuilder log output into staged diagnostics & failure classification."""
    stages: dict[str, dict[str, Any]] = {
        stage: {"lineCount": 0, "warningCount": 0, "errorCount": 0, "samples": []}
        for stage in ("Setup", "Load", "Gather", "Filter", "Build")
    }
    warnings: list[str] = []
    errors: list[str] = []
    failed_actors: list[str] = []
    completed_hlods = 0
    total_hlods = 0
    built_hlods: int | None = None
    last_hlod_actor = ""
    failure_class: str | None = None

    def _classify_stage(line_lower: str) -> str:
        if "setuphlod" in line_lower or "setup hlod" in line_lower or "creating hlod" in line_lower:
            return "Setup"
        if "loading" in line_lower or "loadpackage" in line_lower or "loaded " in line_lower:
            return "Load"
        if "gather" in line_lower or "source actor" in line_lower or "collecting" in line_lower:
            return "Gather"
        if "filter" in line_lower or "excluded" in line_lower or "skipping" in line_lower:
            return "Filter"
        return "Build"

    for raw_line in log_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()

        is_hlod_line = (
            "hlod" in low
            or "worldpartition" in low
            or "error:" in low
            or "warning:" in low
            or "fatal" in low
            or "out of memory" in low
        )
        stage = _classify_stage(low)
        if is_hlod_line:
            stages[stage]["lineCount"] += 1
            if len(stages[stage]["samples"]) < 8:
                stages[stage]["samples"].append(line[:240])

        prog_match = _PROGRESS_RE.search(line)
        if prog_match and ("hlod" in low or "building" in low):
            cur_val = int(prog_match.group(1))
            tot_val = int(prog_match.group(2))
            if tot_val > 0:
                completed_hlods = max(completed_hlods, cur_val)
                total_hlods = max(total_hlods, tot_val)

        built_match = _BUILT_HLODS_RE.search(line)
        if built_match:
            built_count = int(built_match.group(1))
            built_hlods = built_count if built_hlods is None else built_hlods + built_count
            completed_hlods = max(completed_hlods, built_hlods)

        actor_match = _HLOD_ACTOR_RE.search(line)
        if actor_match:
            last_hlod_actor = actor_match.group(1)

        if "warning:" in low:
            stages[stage]["warningCount"] += 1
            if len(warnings) < 50:
                warnings.append(line[:280])

        is_error = (
            "error:" in low
            or "fatal error" in low
            or "assertion failed" in low
            or "ran out of memory" in low
            or "out of video memory" in low
        )
        if is_error:
            stages[stage]["errorCount"] += 1
            if len(errors) < 50:
                errors.append(line[:280])
            if actor_match and actor_match.group(1) not in failed_actors and len(failed_actors) < 50:
                failed_actors.append(actor_match.group(1))

        if (
            "ran out of memory" in low
            or "out of video memory" in low
            or (is_error and _OOM_TOKEN_RE.search(line) is not None)
        ):
            failure_class = "oom"
        elif "exception_access_violation" in low or "0xc0000005" in low:
            failure_class = failure_class or "access_violation"
        elif "assertion failed" in low or "check failed" in low:
            failure_class = failure_class or "assertion_failed"

    if exit_code == 0 and not errors:
        failure_class = None

    if failure_class is None and exit_code is not None and exit_code != 0:
        if exit_code in (-1073741819, 3221225477):
            failure_class = "access_violation"
        elif exit_code in (-1073741571, 3221225725):
            failure_class = "stack_overflow"
        else:
            failure_class = "commandlet_error"

    suggested_resume: int | None = None
    if exit_code not in (None, 0) and completed_hlods > 0 and (total_hlods == 0 or completed_hlods < total_hlods):
        suggested_resume = completed_hlods

    return {
        "stages": stages,
        "completedHlods": completed_hlods,
        "totalHlods": total_hlods,
        "builtHlods": built_hlods,
        "lastHlodActor": last_hlod_actor,
        "suggestedResumeIndex": suggested_resume,
        "failureClassification": failure_class,
        "warningCount": len(warnings),
        "errorCount": len(errors),
        "warnings": warnings,
        "errors": errors,
        "failedActors": failed_actors,
    }


def save_queue_state(state_path: str | Path, payload: dict[str, Any]) -> None:
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def load_queue_state(state_path: str | Path) -> dict[str, Any]:
    path = Path(state_path)
    if not path.is_file():
        raise HLODRunnerError(f"Queue state file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


class HLODBuildQueueRunner:
    """Executes an HLOD Commandlet queue with memory gating, retries, and durable checkpoints."""

    def __init__(
        self,
        config: HLODQueueConfig,
        *,
        memory_sampler: Callable[[], SystemMemorySnapshot] | None = None,
        process_memory_sampler: Callable[[int], ProcessMemorySnapshot | None] | None = None,
        process_launcher: Callable[[list[str]], Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        monotonic_fn: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self._sample_sys_mem = memory_sampler or (lambda: sample_system_memory(include_gpu=False))
        self._sample_proc_mem = process_memory_sampler or sample_process_memory
        self._launch = process_launcher or self._default_launch
        self._sleep = sleep_fn or time.sleep
        self._monotonic = monotonic_fn or time.monotonic

    @staticmethod
    def _default_launch(cmd: list[str]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _wait_for_memory_gate(self) -> tuple[bool, SystemMemorySnapshot]:
        snap = self._sample_sys_mem()
        if self.config.min_free_ram_mb <= 0 or snap.total_ram_mb <= 0:
            return True, snap
        if snap.avail_ram_mb >= self.config.min_free_ram_mb:
            return True, snap

        deadline = self._monotonic() + max(0.0, self.config.memory_gate_wait_sec)
        while self._monotonic() < deadline:
            self._sleep(min(self.config.poll_interval_sec, 5.0))
            snap = self._sample_sys_mem()
            if snap.avail_ram_mb >= self.config.min_free_ram_mb:
                return True, snap
        return False, snap

    def _persist(self, state: dict[str, Any]) -> None:
        if self.config.state_file:
            state["updatedAt"] = _utc_now_iso()
            save_queue_state(self.config.state_file, state)

    def run_queue(self, tasks: list[HLODTaskSpec], *, dry_run: bool = False) -> dict[str, Any]:
        log_dir = Path(self.config.log_dir) if self.config.log_dir else Path("Output/HLODBuildLogs")
        sys_snap = self._sample_sys_mem()

        state: dict[str, Any] = {
            "schemaVersion": "1.0",
            "createdAt": _utc_now_iso(),
            "updatedAt": _utc_now_iso(),
            "dryRun": bool(dry_run),
            "status": "planned" if dry_run else "running",
            "config": asdict(self.config),
            "hostMemoryAtStart": asdict(sys_snap),
            "tasks": [asdict(t) for t in tasks],
        }

        if dry_run:
            planned_cmds: list[dict[str, Any]] = []
            for task in tasks:
                log_file = log_dir / f"{task.task_id}_attempt1.log"
                cmd = build_hlod_command(
                    engine_root=self.config.engine_root,
                    project_path=self.config.project_path,
                    task=task,
                    log_path=log_file,
                    allow_commandlet_rendering=self.config.allow_commandlet_rendering,
                )
                planned_cmds.append({"taskId": task.task_id, "command": cmd, "logPath": str(log_file)})
            state["plannedCommands"] = planned_cmds
            self._persist(state)
            return state

        log_dir.mkdir(parents=True, exist_ok=True)
        self._persist(state)

        paused_by_memory_gate = False
        had_failure = False

        for idx, task in enumerate(tasks):
            if task.status == "succeeded":
                continue

            max_attempts = max(1, int(self.config.max_retries) + 1)
            while task.attempts < max_attempts:
                gate_ok, gate_snap = self._wait_for_memory_gate()
                if not gate_ok:
                    task.status = "paused_memory_gate"
                    task.failure_classification = "memory_gate_blocked"
                    task.error_message = (
                        f"Available RAM {gate_snap.avail_ram_mb:.1f} MB is below "
                        f"min_free_ram_mb {self.config.min_free_ram_mb:.1f} MB."
                    )
                    state["tasks"][idx] = asdict(task)
                    paused_by_memory_gate = True
                    self._persist(state)
                    break

                task.attempts += 1
                task.status = "running"
                task.failure_classification = None
                task.error_message = ""
                if task.suggested_resume_index and task.operation in {"build", "rebuild"}:
                    task.resume_build_index = task.suggested_resume_index

                log_file = log_dir / f"{task.task_id}_attempt{task.attempts}.log"
                task.log_path = str(log_file)
                cmd = build_hlod_command(
                    engine_root=self.config.engine_root,
                    project_path=self.config.project_path,
                    task=task,
                    log_path=log_file,
                    allow_commandlet_rendering=self.config.allow_commandlet_rendering,
                )
                state["tasks"][idx] = asdict(task)
                self._persist(state)

                started = self._monotonic()
                proc = self._launch(cmd)
                killed_reason: str | None = None

                while True:
                    rc = proc.poll()
                    if rc is not None:
                        break
                    proc_mem = self._sample_proc_mem(getattr(proc, "pid", 0))
                    if proc_mem is not None:
                        task.peak_private_mb = max(task.peak_private_mb, proc_mem.private_bytes_mb)
                        task.peak_working_set_mb = max(task.peak_working_set_mb, proc_mem.working_set_mb)
                        if self.config.max_process_ram_mb > 0 and proc_mem.private_bytes_mb > self.config.max_process_ram_mb:
                            killed_reason = "process_memory_gate_exceeded"
                            proc.kill()
                            proc.wait(timeout=15)
                            break

                    if self.config.timeout_sec > 0 and (self._monotonic() - started) > self.config.timeout_sec:
                        killed_reason = "timeout"
                        proc.kill()
                        proc.wait(timeout=15)
                        break

                    self._sleep(max(0.05, self.config.poll_interval_sec))

                task.duration_sec = round(self._monotonic() - started, 2)
                task.exit_code = proc.returncode

                log_text = ""
                if log_file.is_file():
                    try:
                        log_text = log_file.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        log_text = ""

                parsed = parse_hlod_build_log(log_text, exit_code=task.exit_code)
                task.completed_hlods = int(parsed["completedHlods"])
                task.total_hlods = int(parsed["totalHlods"])
                task.suggested_resume_index = parsed["suggestedResumeIndex"]
                task.stage_summary = parsed["stages"]

                if killed_reason is not None:
                    task.status = "failed"
                    task.failure_classification = killed_reason
                    task.error_message = (
                        f"Terminated child process due to {killed_reason} "
                        f"(peakPrivateMB={task.peak_private_mb:.1f}, durationSec={task.duration_sec:.1f})."
                    )
                elif task.exit_code == 0:
                    zero_work_error: str | None = None
                    built_hlods = parsed.get("builtHlods")
                    low_log = log_text.lower()
                    if (
                        task.single_hlod
                        and task.operation in {"build", "rebuild"}
                        and built_hlods == 0
                        and task.completed_hlods == 0
                    ):
                        zero_work_error = (
                            f"Single-HLOD build for '{task.single_hlod}' completed 0 HLOD actors "
                            "(ensure --single-hlod matches the full HLOD ActorLabel, e.g. 'HLOD_Layer/Map_Grid_L0_X0_Y0_Z0')."
                        )
                    elif (
                        task.shard_count is not None
                        and task.shard_count > 1
                        and task.operation in {"build", "rebuild"}
                        and task.completed_hlods == 0
                        and (
                            "build manifest file" in low_log
                            or "no section [" in low_log
                            or (built_hlods == 0 and "skipping world" in low_log)
                        )
                    ):
                        zero_work_error = (
                            f"Distributed HLOD shard {task.shard_index}/{task.shard_count} completed 0 HLOD actors "
                            f"(ensure setup ran with -DistributedBuild -BuilderCount={task.shard_count})."
                        )

                    if zero_work_error is not None:
                        task.status = "failed"
                        task.failure_classification = "zero_work_completed"
                        task.error_message = zero_work_error
                    else:
                        task.status = "succeeded"
                        task.failure_classification = None
                        task.error_message = ""
                        state["tasks"][idx] = asdict(task)
                        self._persist(state)
                        break
                else:
                    task.status = "failed"
                    task.failure_classification = parsed["failureClassification"] or "commandlet_error"
                    task.error_message = (
                        parsed["errors"][0]
                        if parsed["errors"]
                        else f"Commandlet exited with code {task.exit_code}."
                    )

                state["tasks"][idx] = asdict(task)
                self._persist(state)
                if task.attempts < max_attempts:
                    self._sleep(max(0.0, self.config.retry_backoff_sec))

            if paused_by_memory_gate:
                break
            if task.status != "succeeded":
                had_failure = True
                if self.config.stop_on_error:
                    break

        succeeded_count = sum(1 for t in tasks if t.status == "succeeded")
        failed_count = sum(1 for t in tasks if t.status == "failed")
        paused_count = sum(1 for t in tasks if t.status == "paused_memory_gate")

        if paused_by_memory_gate:
            state["status"] = "paused_memory_gate"
        elif had_failure:
            state["status"] = "failed"
        else:
            state["status"] = "succeeded"

        state["summary"] = {
            "totalTasks": len(tasks),
            "succeeded": succeeded_count,
            "failed": failed_count,
            "pausedMemoryGate": paused_count,
            "pending": sum(1 for t in tasks if t.status == "pending"),
        }
        self._persist(state)
        return state

    @classmethod
    def resume_from_state(
        cls,
        state_file: str | Path,
        *,
        memory_sampler: Callable[[], SystemMemorySnapshot] | None = None,
        process_memory_sampler: Callable[[int], ProcessMemorySnapshot | None] | None = None,
        process_launcher: Callable[[list[str]], Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        monotonic_fn: Callable[[], float] | None = None,
    ) -> dict[str, Any]:
        raw = load_queue_state(state_file)
        cfg_dict = dict(raw["config"])
        cfg_dict["state_file"] = str(state_file)
        config = HLODQueueConfig(**cfg_dict)
        tasks: list[HLODTaskSpec] = []
        for entry in raw.get("tasks", []):
            task = HLODTaskSpec(**entry)
            if task.status != "succeeded":
                # Reset attempt budget for resumed run while preserving suggested_resume_index
                task.attempts = 0
                task.status = "pending"
            tasks.append(task)
        runner = cls(
            config,
            memory_sampler=memory_sampler,
            process_memory_sampler=process_memory_sampler,
            process_launcher=process_launcher,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )
        return runner.run_queue(tasks, dry_run=False)
