"""
read_log.py — CLI & helper wrapper for high-efficiency ArduPilot .bin log reading.

Reuses ``src/log_reader.py`` (parallel mmap + struct unpacking, GPS clock
bypass, and segment detection) while enforcing system CPU/memory reservation.

Examples:
    # List available message types and counts (fast Phase-1 scan)
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --list-types

    # Show message headers (column names) for all non-empty types or specific types
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --headers
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --headers --types IMU XKF1 ILB1

    # Parse specific types and print per-instance segment / sample-rate summary
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU XKF1 BARO

    # Filter any multi-instance message (I or C column) to a specific instance
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU BARO XKF1 --instance 0

    # Parse and export to CSV directory (add --split-instances for per-instance CSVs)
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU --out-dir .agent_scratchpad/out

    # Read all parameters (or filter by prefix)
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --params
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --params --param-prefix EAHRS_ EK3_ SCHED_

    # Quick DSF (onboard logging statistics / drops) analysis
    .venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --dsf
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Ensure repository root (or logReader fallback) is importable regardless of cwd
_REPO_ROOT = Path(__file__).resolve().parents[4]
_LOG_READER_FALLBACK = Path("/home/hank/文件/Python/logReader")
for _candidate in (_REPO_ROOT, _LOG_READER_FALLBACK):
    if (_candidate / "src" / "log_reader.py").is_file() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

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


_INSTANCE_CANDIDATE_COLS = ("I", "C", "instance", "Instance", "IMU", "Core")


def detect_instance_column(df: "pd.DataFrame") -> str | None:
    """Return the instance/core identifier column name if present (e.g. 'I' or 'C')."""
    for candidate in _INSTANCE_CANDIDATE_COLS:
        if candidate in df.columns:
            return candidate
    return None


def select_instance(df: "pd.DataFrame", instance: int) -> "pd.DataFrame":
    """Filter any multi-instance DataFrame (sensor 'I', EKF core 'C', etc.) to one instance."""
    inst_col = detect_instance_column(df)
    if inst_col is None:
        return df.copy()
    return df.loc[df[inst_col] == instance].reset_index(drop=True)


def split_by_instance(df: "pd.DataFrame") -> dict[int | str | None, "pd.DataFrame"]:
    """Split a DataFrame by its instance/core column; returns {None: df} if single-instance."""
    inst_col = detect_instance_column(df)
    if inst_col is None or df.empty:
        return {None: df}
    return {
        inst: sub.reset_index(drop=True)
        for inst, sub in df.groupby(inst_col, sort=True)
    }


def get_message_headers(
    bin_path: str,
    types: list[str] | tuple[str, ...] | None = None,
    include_empty: bool = False,
) -> dict[str, list[str]]:
    """Fast Phase-1 scan returning {msg_type: [column_names]} without unpacking rows."""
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
        target_set = set(types) if types else None
        headers: dict[str, list[str]] = {}
        for name, tid in mlog.name_to_id.items():
            if target_set is not None and name not in target_set:
                continue
            offsets = mlog.offsets[tid] if tid < len(mlog.offsets) else []
            if not include_empty and not offsets and target_set is None:
                continue
            fmt = mlog.formats.get(tid) if isinstance(mlog.formats, dict) else (
                mlog.formats[tid] if tid < len(mlog.formats) else None
            )
            if fmt is not None and hasattr(fmt, "columns"):
                headers[name] = list(fmt.columns)
        return dict(sorted(headers.items(), key=lambda kv: kv[0]))
    finally:
        if hasattr(mlog, "close"):
            mlog.close()


def read_parameters(
    bin_path: str,
    prefixes: list[str] | tuple[str, ...] | None = None,
) -> dict[str, float]:
    """Read PARM entries from a .bin log, returning {name: latest_value} sorted by name.

    Decodes fixed-width byte names cleanly and optionally filters by parameter
    name prefixes (case-insensitive).
    """
    if not os.path.isfile(bin_path):
        raise FileNotFoundError(f"Log file not found: {bin_path}")

    dfs = parse_bin_log(bin_path, ["PARM"], ignore_gps_clock=True)
    parm_df = dfs.get("PARM")
    if parm_df is None or parm_df.empty:
        return {}

    df = parm_df.copy()
    df["Name"] = df["Name"].apply(
        lambda x: x.decode("utf-8", "replace").rstrip("\x00")
        if isinstance(x, (bytes, bytearray))
        else str(x).rstrip("\x00")
    )
    df = df.drop_duplicates(subset=["Name"], keep="last")

    if prefixes:
        upper_prefixes = tuple(p.upper() for p in prefixes)
        df = df[df["Name"].str.upper().str.startswith(upper_prefixes)]

    df = df.sort_values("Name")
    return {str(row["Name"]): float(row["Value"]) for _, row in df.iterrows()}


def analyze_dsf(bin_path: str) -> dict[str, float | int]:
    """Summarize DSF (onboard logging statistics) including dropped writes and buffer headroom."""
    if not os.path.isfile(bin_path):
        raise FileNotFoundError(f"Log file not found: {bin_path}")

    dfs = parse_bin_log(bin_path, ["DSF"], ignore_gps_clock=True)
    df = dfs.get("DSF")
    if df is None or df.empty:
        return {"rows": 0}

    duration_s = (
        float(df["TimeUS"].iloc[-1] - df["TimeUS"].iloc[0]) * 1e-6
        if "TimeUS" in df.columns and len(df) > 1
        else 0.0
    )
    dp = df["Dp"] if "Dp" in df.columns else None
    dp_sum = int(dp.sum()) if dp is not None else 0
    dp_max = int(dp.max()) if dp is not None else 0
    dp_nonzero = int((dp > 0).sum()) if dp is not None else 0

    return {
        "rows": int(len(df)),
        "duration_s": duration_s,
        "dp_sum": dp_sum,
        "dp_max": dp_max,
        "dp_nonzero_rows": dp_nonzero,
        "dp_nonzero_pct": (100.0 * dp_nonzero / len(df)) if len(df) else 0.0,
        "bytes_mean": float(df["Bytes"].mean()) if "Bytes" in df.columns else 0.0,
        "bytes_max": int(df["Bytes"].max()) if "Bytes" in df.columns else 0,
        "fmn_min": int(df["FMn"].min()) if "FMn" in df.columns else 0,
        "fav_mean": float(df["FAv"].mean()) if "FAv" in df.columns else 0.0,
        "fmx_max": int(df["FMx"].max()) if "FMx" in df.columns else 0,
    }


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
        "--headers",
        action="store_true",
        help="List message headers (column names) via fast Phase-1 scan without unpacking.",
    )
    parser.add_argument(
        "--include-empty",
        action="store_true",
        help="With --headers, include FMT message types that have 0 samples.",
    )
    parser.add_argument(
        "--dsf",
        action="store_true",
        help="Run quick DSF analysis (dropped log writes, throughput, buffer headroom).",
    )
    parser.add_argument(
        "--params",
        action="store_true",
        help="Extract and print PARM parameters (latest value per parameter).",
    )
    parser.add_argument(
        "--param-prefix",
        nargs="+",
        default=None,
        help="Optional parameter name prefixes to filter when using --params (e.g. EAHRS_ EK3_).",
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
        "--instance",
        type=int,
        default=None,
        help="Filter all multi-instance types (I/C/instance/IMU/Core) to a specific instance.",
    )
    parser.add_argument(
        "--imu-instance",
        type=int,
        default=None,
        help="Filter IMU DataFrame to a specific hardware instance (overrides --instance for IMU).",
    )
    parser.add_argument(
        "--split-instances",
        action="store_true",
        help="When using --out-dir, write separate <TYPE>_<inst>.csv files per instance.",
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

    if args.headers:
        headers = get_message_headers(
            args.bin_path,
            types=args.types if args.types else None,
            include_empty=args.include_empty,
        )
        print(f"Found {len(headers)} message headers in {args.bin_path}:")
        for name, cols in headers.items():
            print(f"  {name:<10s} : {', '.join(cols)}")
        return 0

    if args.params:
        params = read_parameters(args.bin_path, prefixes=args.param_prefix)
        print(f"Found {len(params)} parameters in {args.bin_path}:")
        for name, val in params.items():
            print(f"  {name:<20s} = {val}")
        if args.out_dir and params:
            import pandas as pd

            os.makedirs(args.out_dir, exist_ok=True)
            out_path = os.path.join(args.out_dir, "PARM.csv")
            pd.DataFrame(
                [{"Name": k, "Value": v} for k, v in params.items()]
            ).to_csv(out_path, index=False)
            print(f"Saved {out_path}")
        if not args.types and not args.dsf:
            return 0

    if args.dsf:
        stats = analyze_dsf(args.bin_path)
        if stats["rows"] == 0:
            print(f"[DSF] empty (0 rows) in {args.bin_path}")
        else:
            print(f"DSF Summary for {args.bin_path}:")
            print(
                f"  samples={stats['rows']}, duration={stats['duration_s']:.1f}s"
            )
            print(
                f"  drops: Dp_sum={stats['dp_sum']}, Dp_max={stats['dp_max']}, "
                f"intervals_with_drops={stats['dp_nonzero_rows']}/{stats['rows']} "
                f"({stats['dp_nonzero_pct']:.1f}%)"
            )
            print(
                f"  throughput: Bytes_mean={stats['bytes_mean']:.0f} B/period, "
                f"Bytes_max={stats['bytes_max']} B/period"
            )
            print(
                f"  free_buffer: FMn_min={stats['fmn_min']} B, "
                f"FAv_mean={stats['fav_mean']:.0f} B, FMx_max={stats['fmx_max']} B"
            )
        if not args.types:
            return 0

    if not args.types:
        parser.error("Specify --types <MSG ...>, --params, --headers, --dsf, or --list-types.")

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

    if args.instance is not None:
        for name, df in list(dfs.items()):
            if not df.empty:
                dfs[name] = select_instance(df, instance=args.instance)

    if args.imu_instance is not None and "IMU" in dfs and not dfs["IMU"].empty:
        # If --instance already filtered IMU to another value, re-reading isn't needed unless both differ;
        # apply --imu-instance directly when --instance wasn't set.
        if args.instance is None:
            dfs["IMU"] = select_imu_instance(dfs["IMU"], instance=args.imu_instance)

    for name, df in dfs.items():
        if df.empty:
            print(f"[{name}] empty (0 rows)")
            continue
        inst_map = split_by_instance(df)
        for inst, sub in inst_map.items():
            label = f"{name}[{inst}]" if inst is not None else name
            seg = get_longest_segment(sub) if "TimeUS" in sub.columns else None
            if seg and seg.samples > 0:
                print(
                    f"[{label}] rows={len(sub)}, cols={len(sub.columns)}, "
                    f"longest_seg={seg.samples} pts @ {seg.fs:.1f} Hz "
                    f"({seg.duration_s:.1f}s, {seg.total_segments} segments)"
                )
            else:
                print(f"[{label}] rows={len(sub)}, cols={len(sub.columns)}")

    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)
        for name, df in dfs.items():
            if df.empty:
                continue
            if args.split_instances:
                for inst, sub in split_by_instance(df).items():
                    suffix = f"_{inst}" if inst is not None else ""
                    out_path = os.path.join(args.out_dir, f"{name}{suffix}.csv")
                    sub.to_csv(out_path, index=False)
                    print(f"Saved {out_path}")
            else:
                out_path = os.path.join(args.out_dir, f"{name}.csv")
                df.to_csv(out_path, index=False)
                print(f"Saved {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
