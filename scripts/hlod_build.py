#!/usr/bin/env python3
"""Standalone CLI for UE 5.7/5.6 World Partition HLOD Commandlet orchestration.

Examples:
  py -3.12 scripts/hlod_build.py plan --engine-root E:/EPICGAME/UE_5.7 \
      --project E:/WorkSpace/UETest/UEAKDev_OpenWorld57_20261202/UEAKDev_OpenWorld57_20261202.uproject \
      --map /Game/Maps/OpenWorld --op setup --op build

  py -3.12 scripts/hlod_build.py run --engine-root E:/EPICGAME/UE_5.7 \
      --project ... --map /Game/Maps/OpenWorld --op setup --op build \
      --min-free-ram-mb 4096 --state-file Output/hlod_queue.json

  py -3.12 scripts/hlod_build.py resume --state-file Output/hlod_queue.json

  py -3.12 scripts/hlod_build.py parse-log --log-file Output/HLODBuildLogs/001_OpenWorld_build_attempt1.log
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.hlod_build_runner import (  # noqa: E402
    HLOD_OPERATIONS,
    HLODBuildQueueRunner,
    HLODQueueConfig,
    HLODRunnerError,
    load_queue_state,
    parse_hlod_build_log,
    plan_hlod_queue,
)


def _load_maps_list(args: argparse.Namespace) -> list[str]:
    maps = list(args.map or [])
    if args.maps_file:
        for line in Path(args.maps_file).read_text(encoding="utf-8").splitlines():
            cleaned = line.strip()
            if cleaned and not cleaned.startswith("#"):
                maps.append(cleaned)
    return maps


def _add_queue_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--engine-root", required=True, help="Path to UE 5.7/5.6 engine root")
    parser.add_argument("--project", required=True, help="Path to target .uproject")
    parser.add_argument("--map", action="append", default=[], help="/Game/... map path (repeatable)")
    parser.add_argument("--maps-file", default="", help="Optional text file listing one /Game/... map per line")
    parser.add_argument(
        "--op",
        action="append",
        choices=list(HLOD_OPERATIONS),
        required=True,
        help="HLOD operation(s) to run per map in order (repeatable)",
    )
    parser.add_argument("--hlod-layer", default="", help="Optional -BuildHLODLayer=<Name> filter")
    parser.add_argument(
        "--single-hlod",
        action="append",
        default=[],
        help="Optional -BuildSingleHLOD=<ActorLabel> (full HLOD actor label, repeatable)",
    )
    parser.add_argument("--distributed-shards", type=int, default=1, help="Split build across K -DistributedBuild shards")
    parser.add_argument("--resume-build", type=int, default=None, help="Optional initial -ResumeBuild=<N> index")
    parser.add_argument("--reuse-parent-branch-hlods", action="store_true", help="Pass UE 5.7 -ReuseParentBranchHLODs")
    parser.add_argument("--state-file", default="", help="JSON checkpoint state file path")
    parser.add_argument("--log-dir", default="Output/HLODBuildLogs", help="Directory for Commandlet logs")
    parser.add_argument("--min-free-ram-mb", type=float, default=4096.0, help="Pre-launch host free RAM gate (MB)")
    parser.add_argument("--max-process-ram-mb", type=float, default=0.0, help="Optional per-process PrivateBytes kill cap (MB)")
    parser.add_argument("--memory-gate-wait-sec", type=float, default=30.0, help="Seconds to wait for RAM gate recovery")
    parser.add_argument("--timeout-sec", type=float, default=7200.0, help="Per-task Commandlet timeout (seconds)")
    parser.add_argument("--max-retries", type=int, default=1, help="Retries per failed task")
    parser.add_argument("--stop-on-error", action="store_true", help="Stop queue immediately on first failed task")
    parser.add_argument("--no-rendering", action="store_true", help="Do not pass -AllowCommandletRendering")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="UEAgentKit standalone HLOD Commandlet orchestrator")
    sub = parser.add_subparsers(dest="command", required=True)

    plan_p = sub.add_parser("plan", help="Dry-run plan HLOD queue and print exact Commandlet commands")
    _add_queue_args(plan_p)

    run_p = sub.add_parser("run", help="Execute HLOD Commandlet queue with memory gate and checkpoints")
    _add_queue_args(run_p)

    resume_p = sub.add_parser("resume", help="Resume a paused or failed HLOD queue from state JSON")
    resume_p.add_argument("--state-file", required=True, help="Existing JSON checkpoint file")

    status_p = sub.add_parser("status", help="Inspect current JSON checkpoint state")
    status_p.add_argument("--state-file", required=True, help="Existing JSON checkpoint file")

    parse_p = sub.add_parser("parse-log", help="Parse a WorldPartitionHLODsBuilder log into staged diagnostics")
    parse_p.add_argument("--log-file", required=True, help="Path to Commandlet log file")
    parse_p.add_argument("--exit-code", type=int, default=None, help="Optional exit code for failure classification")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in {"plan", "run"}:
            maps = _load_maps_list(args)
            tasks = plan_hlod_queue(
                maps=maps,
                operations=list(args.op),
                hlod_layer=args.hlod_layer,
                single_hlods=list(args.single_hlod or []),
                distributed_shards=args.distributed_shards,
                resume_build_index=args.resume_build,
                reuse_parent_branch_hlods=bool(args.reuse_parent_branch_hlods),
            )
            config = HLODQueueConfig(
                engine_root=args.engine_root,
                project_path=args.project,
                state_file=args.state_file,
                log_dir=args.log_dir,
                min_free_ram_mb=args.min_free_ram_mb,
                max_process_ram_mb=args.max_process_ram_mb,
                memory_gate_wait_sec=args.memory_gate_wait_sec,
                timeout_sec=args.timeout_sec,
                max_retries=args.max_retries,
                stop_on_error=bool(args.stop_on_error),
                allow_commandlet_rendering=not bool(args.no_rendering),
            )
            runner = HLODBuildQueueRunner(config)
            result = runner.run_queue(tasks, dry_run=(args.command == "plan"))
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if result.get("status") in {"planned", "succeeded"} else 2

        if args.command == "resume":
            result = HLODBuildQueueRunner.resume_from_state(args.state_file)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if result.get("status") == "succeeded" else 2

        if args.command == "status":
            state = load_queue_state(args.state_file)
            print(json.dumps(state, indent=2, ensure_ascii=False))
            return 0

        if args.command == "parse-log":
            text = Path(args.log_file).read_text(encoding="utf-8", errors="replace")
            report = parse_hlod_build_log(text, exit_code=args.exit_code)
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0
    except HLODRunnerError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
