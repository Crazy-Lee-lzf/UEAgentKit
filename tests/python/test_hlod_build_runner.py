"""Unit tests for Phase P1 standalone HLOD Commandlet orchestrator and log parser."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.hlod_build_runner import (  # noqa: E402
    HLODBuildQueueRunner,
    HLODQueueConfig,
    HLODRunnerError,
    HLODTaskSpec,
    ProcessMemorySnapshot,
    SystemMemorySnapshot,
    build_hlod_command,
    parse_hlod_build_log,
    plan_hlod_queue,
)


class _FakeProcess:
    def __init__(self, *, exit_code: int = 0, polls_before_exit: int = 1, pid: int = 4242) -> None:
        self._exit_code = exit_code
        self._polls_left = polls_before_exit
        self.returncode: int | None = None
        self.pid = pid
        self.killed = False

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        if self._polls_left <= 0:
            self.returncode = self._exit_code
            return self.returncode
        self._polls_left -= 1
        return None

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            self.returncode = self._exit_code
        return self.returncode


class HLODBuildRunnerTests(unittest.TestCase):
    def test_build_hlod_command_flags_and_safety_invariants(self) -> None:
        task_setup = HLODTaskSpec(task_id="001", map_path="/Game/Maps/OpenWorld", operation="setup")
        cmd_setup = build_hlod_command(
            engine_root="E:/EPICGAME/UE_5.7",
            project_path="E:/Proj/Game.uproject",
            task=task_setup,
        )
        self.assertIn("-SetupHLODs", cmd_setup)
        self.assertIn("-NullRHI", cmd_setup)
        self.assertNotIn("-AllowCommandletRendering", cmd_setup)
        self.assertIn("-SkipSubmit", cmd_setup)
        self.assertIn("-nop4", cmd_setup)

        task_build = HLODTaskSpec(
            task_id="002",
            map_path="/Game/Maps/OpenWorld",
            operation="build",
            hlod_layer="HLOD0_Instancing",
            shard_index=1,
            shard_count=4,
            resume_build_index=12,
            reuse_parent_branch_hlods=True,
        )
        cmd_build = build_hlod_command(
            engine_root="E:/EPICGAME/UE_5.7",
            project_path="E:/Proj/Game.uproject",
            task=task_build,
            log_path="Output/test.log",
        )
        self.assertIn("-BuildHLODs", cmd_build)
        self.assertIn("-AllowCommandletRendering", cmd_build)
        self.assertNotIn("-NullRHI", cmd_build)
        self.assertIn("-BuildHLODLayer=HLOD0_Instancing", cmd_build)
        self.assertIn("-DistributedBuild", cmd_build)
        self.assertIn("-BuilderCount=4", cmd_build)
        self.assertIn("-BuilderIdx=1", cmd_build)
        self.assertIn("-ResumeBuild=12", cmd_build)
        self.assertIn("-ReuseParentBranchHLODs", cmd_build)
        self.assertTrue(any(arg.startswith("-abslog=") for arg in cmd_build))

        with self.assertRaises(HLODRunnerError):
            build_hlod_command(
                engine_root="E:/EPICGAME/UE_5.7",
                project_path="E:/Proj/Game.uproject",
                task=HLODTaskSpec(task_id="bad", map_path="/Engine/Maps/Entry", operation="setup"),
            )

    def test_plan_hlod_queue_expands_maps_ops_shards_and_single_hlods(self) -> None:
        tasks = plan_hlod_queue(
            maps=["/Game/Maps/SubA", "/Game/Maps/SubB"],
            operations=["setup", "build"],
            distributed_shards=2,
        )
        # P1-15: 2 maps * (1 distributed setup + 2 build shards + 1 auto-appended finalize) = 8 tasks
        self.assertEqual(len(tasks), 8)
        self.assertEqual(tasks[0].operation, "setup")
        self.assertEqual(tasks[0].shard_count, 2)
        self.assertIsNone(tasks[0].shard_index)
        self.assertEqual(tasks[1].shard_index, 0)
        self.assertEqual(tasks[2].shard_index, 1)
        self.assertEqual(tasks[3].operation, "finalize")
        self.assertEqual(tasks[3].shard_count, 2)

        setup_cmd = build_hlod_command(
            engine_root="E:/EPICGAME/UE_5.7",
            project_path="E:/Proj/Game.uproject",
            task=tasks[0],
        )
        self.assertIn("-SetupHLODs", setup_cmd)
        self.assertIn("-DistributedBuild", setup_cmd)
        self.assertIn("-BuilderCount=2", setup_cmd)
        self.assertFalse(any(a.startswith("-BuilderIdx=") for a in setup_cmd))

        finalize_cmd = build_hlod_command(
            engine_root="E:/EPICGAME/UE_5.7",
            project_path="E:/Proj/Game.uproject",
            task=tasks[3],
        )
        self.assertIn("-FinalizeHLODs", finalize_cmd)
        self.assertIn("-DistributedBuild", finalize_cmd)
        self.assertIn("-BuilderCount=2", finalize_cmd)

        single_tasks = plan_hlod_queue(
            maps=["/Game/Maps/OpenWorld"],
            operations=["build"],
            single_hlods=["HLOD0_Actor_A", "HLOD0_Actor_B"],
        )
        self.assertEqual(len(single_tasks), 2)
        self.assertEqual(single_tasks[0].single_hlod, "HLOD0_Actor_A")
        self.assertEqual(single_tasks[1].single_hlod, "HLOD0_Actor_B")

    def test_parse_log_ignores_bloom_substring_and_detects_zero_work(self) -> None:
        # P1-17/P1-19 regression: "r.BloomQuality:5" must NEVER trigger false-positive "oom" on clean exit!
        clean_log = "\n".join(
            [
                "LogConsoleManager: Display: r.BloomQuality:5",
                "LogWorldPartitionHLODsBuilder: Display: #### Built 4 HLOD actors ####",
            ]
        )
        clean_report = parse_hlod_build_log(clean_log, exit_code=0)
        self.assertIsNone(clean_report["failureClassification"])
        self.assertEqual(clean_report["builtHlods"], 4)
        self.assertEqual(clean_report["completedHlods"], 4)

        # P1-15 regression: single-HLOD build exiting 0 with "Built 0 HLOD actors" must fail with zero_work_completed.
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "zero_work.json"
            log_dir = Path(tmpdir) / "logs"

            def _launch_zero(cmd: list[str]) -> _FakeProcess:
                for arg in cmd:
                    if arg.startswith("-abslog="):
                        lp = Path(arg.split("=", 1)[1])
                        lp.parent.mkdir(parents=True, exist_ok=True)
                        lp.write_text(
                            "LogWorldPartitionHLODsBuilder: Display: #### Built 0 HLOD actors ####\n",
                            encoding="utf-8",
                        )
                return _FakeProcess(exit_code=0, polls_before_exit=0)

            cfg = HLODQueueConfig(
                engine_root="E:/EPICGAME/UE_5.7",
                project_path="E:/Proj/Game.uproject",
                state_file=str(state_file),
                log_dir=str(log_dir),
                min_free_ram_mb=512.0,
                poll_interval_sec=0.01,
                max_retries=0,
            )
            good_mem = SystemMemorySnapshot(total_ram_mb=32768.0, avail_ram_mb=16384.0, memory_load_pct=50.0)
            tasks = plan_hlod_queue(
                maps=["/Game/Maps/OpenWorld"],
                operations=["build"],
                single_hlods=["WrongActorName"],
            )
            runner = HLODBuildQueueRunner(
                cfg,
                memory_sampler=lambda: good_mem,
                process_launcher=_launch_zero,
                sleep_fn=lambda _s: None,
            )
            res = runner.run_queue(tasks)
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["tasks"][0]["failure_classification"], "zero_work_completed")

    def test_parse_hlod_build_log_extracts_stages_progress_and_oom(self) -> None:
        sample_log = "\n".join(
            [
                "LogWorldPartitionHLODsBuilder: Display: SetupHLODs started for /Game/Maps/OpenWorld",
                "LogWorldPartitionHLODsBuilder: Display: Loading source actors for cell",
                "LogWorldPartitionHLODsBuilder: Warning: Skipping excluded actor StaticMeshActor_1",
                "LogWorldPartitionHLODsBuilder: Display: Building HLOD [7/20] WorldPartitionHLOD_Cell7",
                "LogMemory: Error: Ran out of memory allocating 536870912 bytes for WorldPartitionHLOD_Cell8",
            ]
        )
        report = parse_hlod_build_log(sample_log, exit_code=1)
        self.assertEqual(report["completedHlods"], 7)
        self.assertEqual(report["totalHlods"], 20)
        self.assertEqual(report["suggestedResumeIndex"], 7)
        self.assertEqual(report["failureClassification"], "oom")
        self.assertEqual(report["warningCount"], 1)
        self.assertEqual(report["errorCount"], 1)
        self.assertIn("WorldPartitionHLOD_Cell8", report["failedActors"])
        for stage in ("Setup", "Load", "Gather", "Filter", "Build"):
            self.assertIn(stage, report["stages"])

    def test_queue_memory_gate_pause_and_resume_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "queue_state.json"
            log_dir = Path(tmpdir) / "logs"

            # First run: host RAM below gate -> pauses cleanly without launching process
            launched: list[list[str]] = []
            low_mem = SystemMemorySnapshot(total_ram_mb=32768.0, avail_ram_mb=1024.0, memory_load_pct=96.0)
            cfg = HLODQueueConfig(
                engine_root="E:/EPICGAME/UE_5.7",
                project_path="E:/Proj/Game.uproject",
                state_file=str(state_file),
                log_dir=str(log_dir),
                min_free_ram_mb=4096.0,
                memory_gate_wait_sec=0.0,
                poll_interval_sec=0.01,
                max_retries=0,
            )
            tasks = plan_hlod_queue(maps=["/Game/Maps/M1", "/Game/Maps/M2"], operations=["setup"])
            runner = HLODBuildQueueRunner(
                cfg,
                memory_sampler=lambda: low_mem,
                process_launcher=lambda cmd: (launched.append(cmd), _FakeProcess(exit_code=0))[1],
                sleep_fn=lambda _s: None,
            )
            paused = runner.run_queue(tasks)
            self.assertEqual(paused["status"], "paused_memory_gate")
            self.assertEqual(len(launched), 0)
            self.assertTrue(state_file.is_file())

            # Resume run: host RAM recovered -> both tasks succeed
            good_mem = SystemMemorySnapshot(total_ram_mb=32768.0, avail_ram_mb=16384.0, memory_load_pct=50.0)
            resumed = HLODBuildQueueRunner.resume_from_state(
                state_file,
                memory_sampler=lambda: good_mem,
                process_memory_sampler=lambda _pid: ProcessMemorySnapshot(512.0, 600.0, 650.0),
                process_launcher=lambda cmd: (launched.append(cmd), _FakeProcess(exit_code=0, polls_before_exit=0))[1],
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(resumed["status"], "succeeded")
            self.assertEqual(resumed["summary"]["succeeded"], 2)
            self.assertEqual(len(launched), 2)

    def test_in_flight_process_memory_watchdog_and_retry_with_resume_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "queue_watchdog.json"
            log_dir = Path(tmpdir) / "logs"
            launched_cmds: list[list[str]] = []
            attempt_counter = {"n": 0}

            def _launch(cmd: list[str]) -> _FakeProcess:
                attempt_counter["n"] += 1
                launched_cmds.append(cmd)
                # Write partial progress log on attempt 1
                for arg in cmd:
                    if arg.startswith("-abslog="):
                        lp = Path(arg.split("=", 1)[1])
                        lp.parent.mkdir(parents=True, exist_ok=True)
                        if attempt_counter["n"] == 1:
                            lp.write_text("Building HLOD [4/10] HLOD_Cell4\n", encoding="utf-8")
                        else:
                            lp.write_text("Building HLOD [10/10] HLOD_Cell10\n", encoding="utf-8")
                if attempt_counter["n"] == 1:
                    return _FakeProcess(exit_code=0, polls_before_exit=5)
                return _FakeProcess(exit_code=0, polls_before_exit=0)

            def _proc_mem(_pid: int) -> ProcessMemorySnapshot:
                if attempt_counter["n"] == 1:
                    return ProcessMemorySnapshot(private_bytes_mb=9500.0, working_set_mb=9600.0, peak_working_set_mb=9600.0)
                return ProcessMemorySnapshot(private_bytes_mb=2000.0, working_set_mb=2200.0, peak_working_set_mb=2200.0)

            cfg = HLODQueueConfig(
                engine_root="E:/EPICGAME/UE_5.7",
                project_path="E:/Proj/Game.uproject",
                state_file=str(state_file),
                log_dir=str(log_dir),
                min_free_ram_mb=1024.0,
                max_process_ram_mb=8192.0,
                poll_interval_sec=0.01,
                max_retries=1,
                retry_backoff_sec=0.0,
            )
            good_mem = SystemMemorySnapshot(total_ram_mb=32768.0, avail_ram_mb=16384.0, memory_load_pct=50.0)
            tasks = plan_hlod_queue(maps=["/Game/Maps/OpenWorld"], operations=["build"])
            runner = HLODBuildQueueRunner(
                cfg,
                memory_sampler=lambda: good_mem,
                process_memory_sampler=_proc_mem,
                process_launcher=_launch,
                sleep_fn=lambda _s: None,
            )
            result = runner.run_queue(tasks)
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(len(launched_cmds), 2)
            # Attempt 2 automatically carries -ResumeBuild=4 from attempt 1's progress log!
            self.assertIn("-ResumeBuild=4", launched_cmds[1])

    def test_cli_plan_subcommand_outputs_valid_json(self) -> None:
        script_path = ROOT / "scripts" / "hlod_build.py"
        completed = subprocess.run(
            [
                sys.executable,
                str(script_path),
                "plan",
                "--engine-root",
                "E:/EPICGAME/UE_5.7",
                "--project",
                "E:/Proj/Game.uproject",
                "--map",
                "/Game/Maps/OpenWorld",
                "--op",
                "setup",
                "--op",
                "build",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        parsed: dict[str, Any] = json.loads(completed.stdout)
        self.assertEqual(parsed["status"], "planned")
        self.assertEqual(len(parsed["plannedCommands"]), 2)


if __name__ == "__main__":
    unittest.main()
