"""
test_write_status.py — Unit tests for uavlogviewer.tools.write_status module.
"""
import unittest
import numpy as np

from uavlogviewer.parsers.base_parser import (
    ParsedLog,
    LazyTimeSeriesDict,
    LazyTimestampsDict,
)
from uavlogviewer.tools.write_status import (
    analyze_dsf_from_parsed,
    analyze_write_status,
    LOW_BUFFER_THRESHOLD_BYTES,
)


def _make_dsf_log(
    t_arr: np.ndarray,
    dp_arr: np.ndarray,
    bytes_arr: np.ndarray | None = None,
    fmn_arr: np.ndarray | None = None,
    fav_arr: np.ndarray | None = None,
    fmx_arr: np.ndarray | None = None,
) -> ParsedLog:
    log = ParsedLog(filename="test.bin", log_type="dataflash")
    fields = ["Dp"]
    log.timestamps["DSF"] = t_arr
    log.time_series["DSF.Dp"] = dp_arr
    if bytes_arr is not None:
        fields.append("Bytes")
        log.time_series["DSF.Bytes"] = bytes_arr
    if fmn_arr is not None:
        fields.append("FMn")
        log.time_series["DSF.FMn"] = fmn_arr
    if fav_arr is not None:
        fields.append("FAv")
        log.time_series["DSF.FAv"] = fav_arr
    if fmx_arr is not None:
        fields.append("FMx")
        log.time_series["DSF.FMx"] = fmx_arr
    log.field_tree["DSF"] = fields
    log.total_log_duration = float(t_arr[-1] - t_arr[0]) if len(t_arr) > 1 else 0.0
    return log


class TestWriteStatusAnalyzer(unittest.TestCase):
    def test_healthy_dsf(self):
        t = np.array([10.0, 11.0, 12.0, 13.0])
        dp = np.array([0, 0, 0, 0])
        b = np.array([10000, 12000, 11000, 11000])
        fmn = np.array([8192, 9000, 10240, 8500])
        fav = np.array([14000, 14500, 15000, 14200])
        fmx = np.array([16384, 16384, 16384, 16384])

        log = _make_dsf_log(t, dp, b, fmn, fav, fmx)
        dsf = analyze_dsf_from_parsed(log)

        self.assertTrue(dsf.available)
        self.assertEqual(dsf.rows, 4)
        self.assertAlmostEqual(dsf.duration_s, 3.0)
        self.assertEqual(dsf.dp_sum, 0)
        self.assertEqual(dsf.dp_max, 0)
        self.assertEqual(dsf.dp_nonzero_rows, 0)
        self.assertAlmostEqual(dsf.dp_nonzero_pct, 0.0)
        self.assertAlmostEqual(dsf.bytes_mean, 11000.0)
        self.assertEqual(dsf.bytes_max, 12000)
        self.assertEqual(dsf.fmn_min, 8192)
        self.assertAlmostEqual(dsf.fav_mean, 14425.0)
        self.assertEqual(dsf.fmx_max, 16384)
        self.assertEqual(dsf.drop_events, [])
        self.assertEqual(dsf.health_level, "healthy")

    def test_warning_low_buffer(self):
        t = np.array([0.0, 1.0, 2.0])
        dp = np.array([0, 0, 0])
        fmn = np.array([8192, LOW_BUFFER_THRESHOLD_BYTES - 512, 6000])
        log = _make_dsf_log(t, dp, fmn_arr=fmn)

        dsf = analyze_dsf_from_parsed(log)
        self.assertTrue(dsf.available)
        self.assertEqual(dsf.dp_sum, 0)
        self.assertEqual(dsf.fmn_min, LOW_BUFFER_THRESHOLD_BYTES - 512)
        self.assertEqual(dsf.health_level, "warning")

    def test_warning_minor_drop(self):
        t = np.array([1.0, 2.0, 3.0, 4.0])
        dp = np.array([0, 3, 0, 0])
        b = np.array([10000, 15000, 10000, 10000])
        fmn = np.array([8000, 2048, 9000, 9000])
        log = _make_dsf_log(t, dp, bytes_arr=b, fmn_arr=fmn)

        dsf = analyze_dsf_from_parsed(log)
        self.assertEqual(dsf.dp_sum, 3)
        self.assertEqual(dsf.dp_max, 3)
        self.assertEqual(dsf.dp_nonzero_rows, 1)
        self.assertAlmostEqual(dsf.dp_nonzero_pct, 25.0)
        self.assertEqual(dsf.health_level, "warning")
        self.assertEqual(len(dsf.drop_events), 1)
        ev = dsf.drop_events[0]
        self.assertAlmostEqual(ev.time_s, 2.0)
        self.assertEqual(ev.dp, 3)
        self.assertEqual(ev.bytes_written, 15000)
        self.assertEqual(ev.free_min, 2048)

    def test_critical_heavy_drops(self):
        t = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
        dp = np.array([0, 12, 5, 0, 4])
        log = _make_dsf_log(t, dp, fmn_arr=np.array([5000, 0, 0, 5000, 1000]))

        dsf = analyze_dsf_from_parsed(log)
        self.assertEqual(dsf.dp_sum, 21)
        self.assertEqual(dsf.dp_max, 12)
        self.assertEqual(dsf.dp_nonzero_rows, 3)
        self.assertAlmostEqual(dsf.dp_nonzero_pct, 60.0)
        self.assertEqual(dsf.health_level, "critical")
        self.assertEqual(len(dsf.drop_events), 3)

    def test_unavailable_dsf_still_computes_streams(self):
        log = ParsedLog(filename="flight.tlog", log_type="tlog")
        # 2 continuous segments separated by a 25s gap
        seg1 = np.linspace(0.0, 10.0, 101)   # 10 Hz
        seg2 = np.linspace(35.0, 55.0, 201)  # 10 Hz (longest)
        log.timestamps["ATTITUDE"] = np.concatenate([seg1, seg2])
        log.field_tree["ATTITUDE"] = ["roll", "pitch"]
        log.time_series["ATTITUDE.roll"] = np.zeros(302)
        log.time_series["ATTITUDE.pitch"] = np.zeros(302)
        log.total_log_duration = 55.0

        report = analyze_write_status(log, scan_core=True, scan_all=False)
        self.assertFalse(report.dsf.available)
        self.assertEqual(report.dsf.health_level, "unavailable")
        self.assertEqual(len(report.streams), 1)
        st = report.streams[0]
        self.assertEqual(st.msg_type, "ATTITUDE")
        self.assertEqual(st.row_count, 302)
        self.assertTrue(st.segments_analyzed)
        self.assertEqual(st.segment_count, 2)
        self.assertAlmostEqual(st.max_gap_s, 25.0, places=2)
        self.assertAlmostEqual(st.longest_duration_s, 20.0, places=2)
        self.assertAlmostEqual(st.longest_fs_hz, 10.0, places=1)

    def test_lazy_loading_hybrid_scan_modes(self):
        unpacked: list[str] = []

        log = ParsedLog(filename="lazy.bin", log_type="dataflash")
        log.field_tree = {
            "DSF": ["Dp", "Bytes", "FMn"],
            "IMU[0]": ["GyrX"],
            "CUSTOM_HEAVY": ["Val"],
        }
        log.message_counts = {
            "DSF": 3,
            "IMU[0]": 100,
            "CUSTOM_HEAVY": 5000,
        }
        log.estimated_rates = {
            "DSF": 1.0,
            "IMU[0]": 50.0,
            "CUSTOM_HEAVY": 250.0,
        }
        log.total_log_duration = 2.0

        def loader(base_mtype: str):
            unpacked.append(base_mtype)
            if base_mtype == "DSF":
                log.timestamps["DSF"] = np.array([0.0, 1.0, 2.0])
                log.time_series["DSF.Dp"] = np.array([0, 0, 0])
                log.time_series["DSF.Bytes"] = np.array([500, 500, 500])
                log.time_series["DSF.FMn"] = np.array([8192, 8192, 8192])
            elif base_mtype == "IMU":
                log.timestamps["IMU[0]"] = np.linspace(0.0, 2.0, 100)
                log.time_series["IMU[0].GyrX"] = np.zeros(100)
            elif base_mtype == "CUSTOM_HEAVY":
                log.timestamps["CUSTOM_HEAVY"] = np.linspace(0.0, 2.0, 5000)
                log.time_series["CUSTOM_HEAVY.Val"] = np.zeros(5000)

        log.time_series = LazyTimeSeriesDict(log, loader=loader)
        log.timestamps = LazyTimestampsDict(log, loader=loader)

        # 1. Home summary mode: scan_core=False, scan_all=False -> only DSF unpacked
        r_home = analyze_write_status(log, scan_core=False, scan_all=False)
        self.assertEqual(unpacked, ["DSF"])
        self.assertTrue(r_home.dsf.available)
        self.assertTrue(r_home.has_unscanned_types)

        # 2. Dialog initial mode: scan_core=True, scan_all=False -> unpacks IMU too, NOT CUSTOM_HEAVY
        unpacked.clear()
        r_core = analyze_write_status(log, scan_core=True, scan_all=False)
        self.assertIn("IMU", unpacked)
        self.assertNotIn("CUSTOM_HEAVY", unpacked)
        self.assertTrue(r_core.has_unscanned_types)

        by_name = {s.msg_type: s for s in r_core.streams}
        self.assertTrue(by_name["IMU[0]"].segments_analyzed)
        self.assertEqual(by_name["IMU[0]"].row_count, 100)
        self.assertFalse(by_name["CUSTOM_HEAVY"].segments_analyzed)
        self.assertEqual(by_name["CUSTOM_HEAVY"].row_count, 5000)
        self.assertAlmostEqual(by_name["CUSTOM_HEAVY"].estimated_rate_hz, 250.0)

        # 3. Full scan mode: scan_all=True -> unpacks CUSTOM_HEAVY too
        r_all = analyze_write_status(log, scan_core=True, scan_all=True)
        self.assertIn("CUSTOM_HEAVY", unpacked)
        self.assertFalse(r_all.has_unscanned_types)
        by_name_all = {s.msg_type: s for s in r_all.streams}
        self.assertTrue(by_name_all["CUSTOM_HEAVY"].segments_analyzed)
        self.assertEqual(by_name_all["CUSTOM_HEAVY"].row_count, 5000)


if __name__ == "__main__":
    unittest.main()
