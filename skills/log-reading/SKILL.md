---
name: log-reading
description: "High-efficiency ArduPilot .bin (DataFlash) log reading and preprocessing using src/log_reader.py and scripts/read_log.py (parallel mmap + struct unpacking, GPS clock bypass, segment detection, and system resource reservation). Use this skill whenever reading, parsing, extracting, or analyzing .bin flight logs, IMU/XKF/BARO/GPS streams, estimating log sample rates, or writing custom binary log readers."
---

# Log Reading

Read ArduPilot `.bin` DataFlash logs at high speed while reserving CPU and memory headroom for the host system.

## Core Rule: Prefer `src/log_reader.py` Over `recv_match()`

Standard `pymavlink` sequential iteration (`mlog.recv_match()`) is single-threaded and slow on large `.bin` files. Always prefer [`src/log_reader.py`](file:///home/hank/文件/Python/logReader/src/log_reader.py), which:

1. **Phase 1 (Format & Offset Scan)**: Uses `mavutil.mavlink_connection()` only to discover `name_to_id`, `formats`, and byte `offsets`, with dynamic `DFReader_binary.init_clock` patching (`ignore_gps_clock`) to skip slow sequential GPS clock scans when not needed.
2. **Phase 2 & 3 (Parallel `mmap` + `struct` Unpacking)**: Dispatches offset chunks to a `ProcessPoolExecutor` where each worker maps the `.bin` file with `mmap.ACCESS_READ`, unpacks records with `struct.Struct.unpack`, and applies `msg_mults` scaling before returning DataFrames.

---

## System Resource Reservation (Mandatory)

High-speed log parsing can easily saturate CPU and RAM if unconstrained. Follow these resource guards:

1. **Reserve CPU Cores for the System**:
   - `parse_bin_log` automatically caps workers via:
     ```python
     cpu_count = os.cpu_count() or 4
     num_workers = max(1, int(max(cpu_count - 4, cpu_count / 2)))
     ```
   - When writing custom parallel parsers, **never** spawn `os.cpu_count()` workers. Always reserve at least `min(4, cpu_count // 2)` cores for the OS, editor, and agent processes.
2. **Avoid Nested Parallelism (No Oversubscription)**:
   - Do **not** call `parse_bin_log()` inside another `ProcessPoolExecutor` or multiprocessing pool. Process multiple `.bin` files sequentially with `parse_bin_log()`, letting each call parallelize internally.
3. **Request Only Needed `target_types`**:
   - Pass the minimal list of message types required (e.g., `["IMU", "XKF1"]`). Parsing unused high-rate types wastes worker CPU, IPC bandwidth, and RAM.
4. **Chunking & Handle Cleanup**:
   - Keep chunk sizes coarse (`chunk_size = max(20_000, len(offsets) // num_workers)`) to avoid IPC pickling overhead.
   - In any custom `mmap` / `mavutil` code, always close `mmap` inside `try ... finally: data_map.close()` and call `mlog.close()` promptly.
   - If working with huge logs and only a few columns or a single segment are needed, filter/slice immediately and drop unused DataFrames.

---

## Quick CLI (`scripts/read_log.py`)

Use [read_log.py](file:///home/hank/文件/Python/logReader/.agents/skills/log-reading/scripts/read_log.py) for fast inspection, summary, or CSV export without writing boilerplate:

```bash
# 1. Fast Phase-1 scan to list message types and counts (no unpacking)
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --list-types

# 1b. Fast Phase-1 scan to inspect message headers / column names (all non-empty or filtered)
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --headers
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --headers --types IMU XKF1 ILB1

# 2. Parallel parse specific types + per-instance segment / sample-rate summary
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU XKF1 BARO

# 2b. Filter all multi-instance types (I / C) to a specific instance
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU BARO XKF1 --instance 0

# 3. Export extracted DataFrames to CSV (use --split-instances for <TYPE>_<inst>.csv)
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --types IMU XKF1 --out-dir .agent_scratchpad/out --split-instances

# 4. Read parameters (all or filtered by prefix, optionally export PARM.csv with --out-dir)
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --params
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --params --param-prefix EAHRS_ EK3_ SCHED_

# 5. Quick DSF (onboard logging drops & write-buffer stats) analysis
.venv/bin/python -u .agents/skills/log-reading/scripts/read_log.py flight.bin --dsf
```

## Standard Usage Workflow

Run log-reading scripts with `.venv/bin/python -u` for unbuffered output.

### 1. Parse `.bin` Log

```python
from src.log_reader import parse_bin_log

# ignore_gps_clock="auto" (default): skips clock scan if GPS/GPS2/TIME are absent
# ignore_gps_clock=True: unconditionally skips clock scan for fastest startup
dfs = parse_bin_log("flight.bin", ["IMU", "XKF1", "BARO"], ignore_gps_clock="auto")
```

- Missing message types return an empty `pd.DataFrame` (preserving columns when format metadata exists).
- Use `ignore_gps_clock=True` when you only rely on `TimeUS` and do not need GPS wall-clock alignment.

### 2. Filter & Split Multi-Instance Streams (`I` / `C`)

ArduPilot logs multiple hardware sensors (`IMU`, `BARO`, `MAG`, `GPS`, `ARSP`, `VIBE`) using column `I` and multiple EKF cores (`XKF1`–`XKF5`, `XKFS`, `XKQ`, `XKY0`, `XKY1`) using column `C`. Always separate instances before computing sample rates, FFT, or time-series diffs:

```python
from src.log_reader import select_imu_instance
from scripts.read_log import select_instance, split_by_instance

df_imu0 = select_imu_instance(dfs["IMU"], instance=0)
df_xkf_core0 = select_instance(dfs["XKF1"], instance=0)

# Or split any multi-instance DataFrame into {instance_id: DataFrame}
baro_by_inst = split_by_instance(dfs["BARO"])
```

### 3. Detect Continuous Segments & Estimate Sample Rate

Logs may contain boot gaps, pauses, or bimodal `dt` spacing (which breaks naive median-`dt` rate estimates). Use `get_longest_segment()` or `estimate_data_rate()`, which compute `fs = (N - 1) / duration_s` on the longest continuous segment (`>100` samples preferred):

```python
from src.log_reader import get_longest_segment, detect_segments, estimate_data_rate

seg = get_longest_segment(df_imu0, time_col="TimeUS", gap_multiplier=20.0, min_gap_s=0.05)
print(f"fs={seg.fs:.1f} Hz, samples={seg.samples}, duration={seg.duration_s:.1f}s, segments={seg.total_segments}")

# Clean continuous DataFrame for FFT / EKF / time-series analysis
df_clean = seg.df
```

### 4. Vector Magnitude Helper

```python
from src.log_reader import compute_vector_magnitude

df_imu0 = compute_vector_magnitude(df_imu0, ["AccX", "AccY", "AccZ"], out_col="acc_mag")
```

### 5. Read Log Parameters (`PARM`)

`PARM` entries store `Name` as fixed-width `bytes`. Use `read_parameters()` from `scripts/read_log.py` to decode names cleanly, deduplicate to the latest value per parameter, and optionally filter by prefix:

```python
from scripts.read_log import read_parameters

params = read_parameters("flight.bin", prefixes=["EAHRS_", "EK3_", "SCHED_"])
for name, val in params.items():
    print(f"{name} = {val}")
```

### 6. Inspect Message Headers (`FMT` Columns)

Use `get_message_headers()` to inspect the exact column names of message types without unpacking data rows:

```python
from scripts.read_log import get_message_headers

headers = get_message_headers("flight.bin", types=["IMU", "XKF1", "ILB1"])
for name, cols in headers.items():
    print(name, cols)
```

### 7. Quick `DSF` Logging Health Analysis

Use `analyze_dsf()` to check for dropped DataFlash writes (`Dp`), write throughput (`Bytes`), and minimum free buffer headroom (`FMn`):

```python
from scripts.read_log import analyze_dsf

stats = analyze_dsf("flight.bin")
print(f"Dp_sum={stats['dp_sum']}, Dp_max={stats['dp_max']}, FMn_min={stats['fmn_min']} B")
```

---

## Checklist Before Running Log Scripts

- [ ] Only required message names are listed in `target_types`.
- [ ] `parse_bin_log()` is not called inside an outer multiprocessing pool.
- [ ] Custom parallel readers reserve cores (`max(1, int(max(cpu_count - 4, cpu_count / 2)))`) and close `mmap` / `mlog` handles.
- [ ] Multi-instance streams (`I` for sensors, `C` for EKF cores) are separated with `select_instance()` / `split_by_instance()` / `select_imu_instance()` before segment/FFT analysis.
- [ ] Sampling rate is taken from `get_longest_segment()` / `estimate_data_rate()`, not raw `1 / median(dt)`.
