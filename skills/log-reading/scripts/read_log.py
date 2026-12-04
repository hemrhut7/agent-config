"""
read_log.py — CLI & helper wrapper for high-efficiency ArduPilot .bin log reading.

Reuses ``src/log_reader.py`` (parallel mmap + struct unpacking, GPS clock
bypass, and segment detection) while enforcing system CPU/memory reservation.

Examples:
    # List available message types and counts (fast Phase-1 scan)
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --list-types

    # Parse specific types and print segment / sample-rate summary
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU XKF1 BARO

    # Parse and export to CSV directory
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU --out-dir .agent_scratchpad/out
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Ensure repository root is importable regardless of current working directory
_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pymavlink import mavutil
from pymavlink.DFReader import DFReader_binary, DFReaderClock_usec

from src.log_reader import (
    get_longest_segment,
    parse_bin_log,
    select_imu_instance,
)


def recommended_worker_count(reserve_cores: int = 4) -> int:
    """Return a system-safe worker count, reserving cores for the OS/agent."""
    cpu_count = os.cpu_count() or 4
    return max(1, int(max(cpu_count - reserve_cores, cpu_count / 2)))


def list_message_types(bin_path: str) -> dict[str, int]:
    """Fast Phase-1 scan of a .bin log returning {msg_type: count} without unpacking."""
    if not os.path.isfile(bin_path):
        raise FileNotFoundError(f"Log file not found: {bin_path}")

    orig_init_clock = DFReader_binary.init_clock

    def fast_init_clock(self):
        self.clock = DFReaderClock_usec()
        self._rewind(keep_messages=True)

    DFReader_binary.init_clock = fast_init_clock
    try:
        mlog = mavutil.mavlink_connection(bin_path)
    finally:
        DFReader_binary.init_clock = orig_init_clock

    try:
        counts: dict[str, int] = {}
        for name, tid in mlog.name_to_id.items():
            offsets = mlog.offsets[tid] if tid < len(mlog.offsets) else []
            if offsets:
                counts[name] = len(offsets)
        return dict(sorted(counts.items(), key=lambda kv: kv[1], reverse=True))
    finally:
        if hasattr(mlog, "close"):
            mlog.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="High-efficiency ArduPilot .bin log reader with system resource reservation."
    )
    parser.add_argument("bin_path", help="Path to the ArduPilot .bin log file.")
    parser.add_argument(
        "--list-types",
        action="store_true",
        help="List available message types and sample counts without full unpacking.",
    )
    parser.add_argument(
        "--types",
        nargs="+",
        default=[],
        help="Message types to extract (e.g. IMU XKF1 BARO).",
    )
    parser.add_argument(
        "--ignore-gps-clock",
        choices=["auto", "true", "false"],
        default="auto",
        help="Bypass sequential GPS clock scan (default: auto).",
    )
    parser.add_argument(
        "--imu-instance",
        type=int,
        default=None,
        help="Filter IMU DataFrame to a specific hardware instance (e.g. 0).",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default=None,
        help="Optional directory to export extracted DataFrames as CSV.",
    )

    args = parser.parse_args()

    if args.list_types:
        counts = list_message_types(args.bin_path)
        print(f"Found {len(counts)} non-empty message types in {args.bin_path}:")
        for name, cnt in counts.items():
            print(f"  {name:<10s} : {cnt}")
        return 0

    if not args.types:
        parser.error("Specify --types <MSG ...> or --list-types.")

    clock_opt: str | bool = (
        True if args.ignore_gps_clock == "true"
        else False if args.ignore_gps_clock == "false"
        else "auto"
    )

    print(
        f"Parsing {args.bin_path} for {args.types} "
        f"(recommended workers={recommended_worker_count()}, cpu_count={os.cpu_count()})..."
    )
    dfs = parse_bin_log(args.bin_path, args.types, ignore_gps_clock=clock_opt)

    if args.imu_instance is not None and "IMU" in dfs and not dfs["IMU"].empty:
        dfs["IMU"] = select_imu_instance(dfs["IMU"], instance=args.imu_instance)

    for name, df in dfs.items():
        if df.empty:
            print(f"[{name}] empty (0 rows)")
            continue
        seg = get_longest_segment(df) if "TimeUS" in df.columns else None
        if seg and seg.samples > 0:
            print(
                f"[{name}] rows={len(df)}, cols={len(df.columns)}, "
                f"longest_seg={seg.samples} pts @ {seg.fs:.1f} Hz "
                f"({seg.duration_s:.1f}s, {seg.total_segments} segments)"
            )
        else:
            print(f"[{name}] rows={len(df)}, cols={len(df.columns)}")

    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)
        for name, df in dfs.items():
            if not df.empty:
                out_path = os.path.join(args.out_dir, f"{name}.csv")
                df.to_csv(out_path, index=False)
                print(f"Saved {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
