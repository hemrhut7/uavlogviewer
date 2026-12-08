"""
write_status.py — Analyzes DataFlash write health (DSF) and per-stream segment/rate statistics.

References the DSF and segment analysis methodology from read_log.py while respecting
ParsedLog lazy-loading semantics so initial file loads only unpack DSF on demand.

Dependencies: numpy, dataclasses, uavlogviewer.parsers.base_parser.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional
import numpy as np

from uavlogviewer.parsers.base_parser import (
    ParsedLog,
    calculate_data_rate,
    detect_segments_from_timestamps,
)

LOW_BUFFER_THRESHOLD_BYTES = 4096
MINOR_DROP_SUM_THRESHOLD = 10
MINOR_DROP_MAX_ROWS = 2

CORE_STREAM_TYPES = frozenset({
    "DSF", "IMU", "ATT", "XKF1", "NKF1", "BARO", "GPS", "POS", "RATE",
    "ARSP", "VIBE", "MAG", "STAT", "MODE",
    "ATTITUDE", "RAW_IMU", "HIGHRES_IMU", "GLOBAL_POSITION_INT",
    "GPS_RAW_INT", "HEARTBEAT", "SYS_STATUS", "DJI",
})


@dataclass
class DSFDropEvent:
    """Single DSF reporting interval where dropped log writes (Dp > 0) occurred."""
    time_s: float
    dp: int
    bytes_written: Optional[int] = None
    free_min: Optional[int] = None
    free_avg: Optional[float] = None
    free_max: Optional[int] = None


@dataclass
class DSFStats:
    """Aggregated DataFlash DSF write statistics and health classification."""
    available: bool = False
    rows: int = 0
    duration_s: float = 0.0
    dp_sum: int = 0
    dp_max: int = 0
    dp_nonzero_rows: int = 0
    dp_nonzero_pct: float = 0.0
    bytes_mean: float = 0.0
    bytes_max: int = 0
    fmn_min: int = 0
    fav_mean: float = 0.0
    fmx_max: int = 0
    has_fmn: bool = False
    drop_events: List[DSFDropEvent] = field(default_factory=list)
    health_level: str = "unavailable"  # "healthy", "warning", "critical", "unavailable"
    health_label: str = "無 DSF 資料"
    health_reason: str = "日誌中未包含 DSF 寫入統計訊息"


@dataclass
class MessageStreamStat:
    """Per-message-stream count, rate, and continuous segment summary."""
    msg_type: str
    row_count: int = 0
    estimated_rate_hz: float = 0.0
    segments_analyzed: bool = False
    segment_count: int = 0
    longest_duration_s: float = 0.0
    longest_samples: int = 0
    longest_fs_hz: float = 0.0
    max_gap_s: float = 0.0


@dataclass
class WriteStatusReport:
    """Complete log write-status report combining DSF metrics and message stream stats."""
    filename: str = ""
    log_type: str = ""
    total_log_duration: float = 0.0
    dsf: DSFStats = field(default_factory=DSFStats)
    streams: List[MessageStreamStat] = field(default_factory=list)
    total_message_types: int = 0
    total_rows: int = 0
    analyzed_segment_types: int = 0
    has_unscanned_types: bool = False


def _find_dsf_key(parsed: ParsedLog) -> Optional[str]:
    """Return the key used for DSF messages in parsed (without unpacking non-DSF keys)."""
    if "DSF" in parsed.field_tree or dict.__contains__(parsed.timestamps, "DSF"):
        return "DSF"
    for key in parsed.field_tree.keys():
        if key == "DSF" or key.startswith("DSF["):
            return key
    for key in dict.keys(parsed.timestamps):
        if key == "DSF" or key.startswith("DSF["):
            return key
    return None


def _classify_dsf_health(
    dp_sum: int,
    dp_max: int,
    dp_nonzero_rows: int,
    has_fmn: bool,
    fmn_min: int,
) -> tuple[str, str, str]:
    if dp_sum == 0:
        if has_fmn and fmn_min < LOW_BUFFER_THRESHOLD_BYTES:
            return (
                "warning",
                "警告 (緩衝偏低)",
                f"無寫入掉包，但最低剩餘緩衝僅 {fmn_min} B (< {LOW_BUFFER_THRESHOLD_BYTES} B)",
            )
        return (
            "healthy",
            "健康 (無掉包)",
            "無寫入掉包且寫入緩衝空間充裕",
        )

    if dp_sum <= MINOR_DROP_SUM_THRESHOLD and dp_nonzero_rows <= MINOR_DROP_MAX_ROWS:
        return (
            "warning",
            "警告 (零星掉包)",
            f"偵測到零星掉包：共 {dp_sum} 筆（{dp_nonzero_rows} 個區間，最高 {dp_max} 筆）",
        )

    return (
        "critical",
        "異常 (寫入掉包)",
        f"偵測到明顯掉包：共 {dp_sum} 筆（{dp_nonzero_rows} 個區間，最高單次 {dp_max} 筆）",
    )


def analyze_dsf_from_parsed(parsed: Optional[ParsedLog]) -> DSFStats:
    """Analyze DataFlash DSF write statistics from a ParsedLog.

    Triggers lazy loading only for DSF (if present), leaving all other message
    types untouched.
    """
    if parsed is None:
        return DSFStats()

    dsf_key = _find_dsf_key(parsed)
    if not dsf_key:
        return DSFStats()

    t_arr = parsed.timestamps.get(dsf_key)
    if t_arr is None or len(t_arr) == 0:
        return DSFStats()

    t_np = np.asarray(t_arr, dtype=np.float64)
    rows = int(len(t_np))
    duration_s = float(t_np[-1] - t_np[0]) if rows > 1 else 0.0

    dsf_fields = set(parsed.field_tree.get(dsf_key, []))

    def _get_col(col: str):
        full_key = f"{dsf_key}.{col}"
        if dict.__contains__(parsed.time_series, full_key):
            return dict.get(parsed.time_series, full_key)
        if not dsf_fields or col in dsf_fields:
            return parsed.time_series.get(full_key)
        return None

    dp_series = _get_col("Dp")
    if dp_series is not None and len(dp_series) == rows:
        dp_np = np.asarray(dp_series, dtype=np.int64)
    else:
        dp_np = np.zeros(rows, dtype=np.int64)

    bytes_series = _get_col("Bytes")
    bytes_np = (
        np.asarray(bytes_series, dtype=np.int64)
        if bytes_series is not None and len(bytes_series) == rows
        else None
    )

    fmn_series = _get_col("FMn")
    fmn_np = (
        np.asarray(fmn_series, dtype=np.int64)
        if fmn_series is not None and len(fmn_series) == rows
        else None
    )

    fav_series = _get_col("FAv")
    fav_np = (
        np.asarray(fav_series, dtype=np.float64)
        if fav_series is not None and len(fav_series) == rows
        else None
    )

    fmx_series = _get_col("FMx")
    fmx_np = (
        np.asarray(fmx_series, dtype=np.int64)
        if fmx_series is not None and len(fmx_series) == rows
        else None
    )

    dp_sum = int(np.sum(dp_np))
    dp_max = int(np.max(dp_np))
    nonzero_indices = np.flatnonzero(dp_np > 0)
    dp_nonzero_rows = int(len(nonzero_indices))
    dp_nonzero_pct = (100.0 * dp_nonzero_rows / rows) if rows > 0 else 0.0

    bytes_mean = float(np.mean(bytes_np)) if bytes_np is not None and rows > 0 else 0.0
    bytes_max = int(np.max(bytes_np)) if bytes_np is not None and rows > 0 else 0

    has_fmn = fmn_np is not None and rows > 0
    fmn_min = int(np.min(fmn_np)) if has_fmn else 0
    fav_mean = float(np.mean(fav_np)) if fav_np is not None and rows > 0 else 0.0
    fmx_max = int(np.max(fmx_np)) if fmx_np is not None and rows > 0 else 0

    drop_events: List[DSFDropEvent] = []
    for idx in nonzero_indices:
        i = int(idx)
        drop_events.append(
            DSFDropEvent(
                time_s=float(t_np[i]),
                dp=int(dp_np[i]),
                bytes_written=int(bytes_np[i]) if bytes_np is not None else None,
                free_min=int(fmn_np[i]) if fmn_np is not None else None,
                free_avg=float(fav_np[i]) if fav_np is not None else None,
                free_max=int(fmx_np[i]) if fmx_np is not None else None,
            )
        )

    health_level, health_label, health_reason = _classify_dsf_health(
        dp_sum=dp_sum,
        dp_max=dp_max,
        dp_nonzero_rows=dp_nonzero_rows,
        has_fmn=has_fmn,
        fmn_min=fmn_min,
    )

    return DSFStats(
        available=True,
        rows=rows,
        duration_s=duration_s,
        dp_sum=dp_sum,
        dp_max=dp_max,
        dp_nonzero_rows=dp_nonzero_rows,
        dp_nonzero_pct=dp_nonzero_pct,
        bytes_mean=bytes_mean,
        bytes_max=bytes_max,
        fmn_min=fmn_min,
        fav_mean=fav_mean,
        fmx_max=fmx_max,
        has_fmn=has_fmn,
        drop_events=drop_events,
        health_level=health_level,
        health_label=health_label,
        health_reason=health_reason,
    )


def _is_core_stream(msg_type: str) -> bool:
    base_type = msg_type.split("[", 1)[0].upper()
    return base_type in CORE_STREAM_TYPES


def analyze_write_status(
    parsed: Optional[ParsedLog],
    scan_core: bool = True,
    scan_all: bool = False,
    extra_scan_types: Optional[Iterable[str]] = None,
) -> WriteStatusReport:
    """Analyze DSF write health and per-message stream counts/segments.

    Args:
        parsed: Target ParsedLog instance.
        scan_core: If True, ensure CORE_STREAM_TYPES are unpacked for segment stats.
        scan_all: If True, unpack all remaining message types for full segment stats.
        extra_scan_types: Optional iterable of additional message types to unpack.
    """
    if parsed is None:
        return WriteStatusReport()

    dsf_stats = analyze_dsf_from_parsed(parsed)
    extra_set = {str(t) for t in extra_scan_types} if extra_scan_types else set()

    # Trigger selective lazy unpacking before collecting the final stream list
    if scan_all or scan_core or extra_set:
        candidate_keys = [k for k in list(parsed.field_tree.keys()) if k != "CALC"]
        for mtype in candidate_keys:
            if dict.__contains__(parsed.timestamps, mtype):
                continue
            should_load = (
                scan_all
                or (scan_core and _is_core_stream(mtype))
                or (mtype in extra_set)
            )
            if should_load:
                # Triggers LazyTimestampsDict.__getitem__ / get if lazy
                _ = parsed.timestamps.get(mtype)

    all_types = (set(parsed.field_tree.keys()) | set(dict.keys(parsed.timestamps))) - {"CALC"}
    streams: List[MessageStreamStat] = []
    total_rows = 0
    analyzed_segment_types = 0

    for mtype in sorted(all_types):
        is_unpacked = dict.__contains__(parsed.timestamps, mtype)
        if is_unpacked:
            t_raw = dict.get(parsed.timestamps, mtype)
            t_arr = np.asarray(t_raw, dtype=np.float64) if t_raw is not None else np.array([], dtype=np.float64)
            row_count = int(len(t_arr))
            segs = detect_segments_from_timestamps(t_arr) if row_count > 0 else []
            longest = next((s for s in segs if s.is_longest), segs[0] if segs else None)

            max_gap_s = 0.0
            if row_count >= 2:
                diffs = np.diff(t_arr)
                pos = diffs[diffs > 0]
                if len(pos) > 0:
                    max_gap_s = float(np.max(pos))

            est_rate = parsed.estimated_rates.get(mtype, 0.0)
            if est_rate <= 0.0:
                est_rate = longest.fs if (longest and longest.fs > 0) else calculate_data_rate(t_arr)

            streams.append(
                MessageStreamStat(
                    msg_type=mtype,
                    row_count=row_count,
                    estimated_rate_hz=float(est_rate),
                    segments_analyzed=True,
                    segment_count=len(segs),
                    longest_duration_s=float(longest.duration) if longest else 0.0,
                    longest_samples=int(longest.samples) if longest else 0,
                    longest_fs_hz=float(longest.fs) if longest else 0.0,
                    max_gap_s=max_gap_s,
                )
            )
            analyzed_segment_types += 1
        else:
            row_count = int(parsed.message_counts.get(mtype, 0))
            est_rate = float(parsed.estimated_rates.get(mtype, 0.0))
            streams.append(
                MessageStreamStat(
                    msg_type=mtype,
                    row_count=row_count,
                    estimated_rate_hz=est_rate,
                    segments_analyzed=False,
                )
            )

        total_rows += row_count

    streams.sort(key=lambda s: (-s.row_count, s.msg_type))
    has_unscanned = any(not s.segments_analyzed for s in streams)

    return WriteStatusReport(
        filename=parsed.filename,
        log_type=parsed.log_type,
        total_log_duration=float(parsed.total_log_duration),
        dsf=dsf_stats,
        streams=streams,
        total_message_types=len(streams),
        total_rows=total_rows,
        analyzed_segment_types=analyzed_segment_types,
        has_unscanned_types=has_unscanned,
    )
