"""
test_write_status_ui.py — UI & integration tests for WriteStatusDialog and Sidebar write-status card.
"""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import unittest
from unittest.mock import patch
import numpy as np
from PySide6.QtWidgets import QApplication

from uavlogviewer.gui.main_window import MainWindow
from uavlogviewer.models.chart_store import ChartStore
from uavlogviewer.models.log_session import LogSession
from uavlogviewer.parsers.base_parser import (
    ParsedLog,
    LazyTimeSeriesDict,
    LazyTimestampsDict,
)
from uavlogviewer.widgets.write_status_dialog import WriteStatusDialog

app = QApplication.instance() or QApplication([])


def _build_dsf_parsed_log(
    filename: str = "flight1.bin",
    dp_vals: list[int] | None = None,
    fmn_vals: list[int] | None = None,
    with_lazy_extra: bool = False,
) -> ParsedLog:
    log = ParsedLog(filename=filename, log_type="dataflash")
    t_dsf = np.array([10.0, 11.0, 12.0, 13.0])
    dp = np.array(dp_vals if dp_vals is not None else [0, 4, 0, 15], dtype=np.int64)
    b = np.array([8000, 12000, 9000, 16000], dtype=np.int64)
    fmn = np.array(fmn_vals if fmn_vals is not None else [8192, 2048, 8192, 512], dtype=np.int64)
    fav = np.array([12000, 6000, 12000, 3000], dtype=np.float64)
    fmx = np.array([16384, 16384, 16384, 16384], dtype=np.int64)

    t_imu = np.linspace(10.0, 13.0, 301)

    if with_lazy_extra:
        log.field_tree = {
            "DSF": ["Dp", "Bytes", "FMn", "FAv", "FMx"],
            "IMU[0]": ["GyrX"],
            "RAW_EXTRA": ["V1"],
        }
        log.message_counts = {"DSF": 4, "IMU[0]": 301, "RAW_EXTRA": 50}
        log.estimated_rates = {"DSF": 1.0, "IMU[0]": 100.0, "RAW_EXTRA": 16.6}
        log.total_log_duration = 3.0

        def loader(base_mtype: str):
            if base_mtype == "DSF":
                log.timestamps["DSF"] = t_dsf
                log.time_series["DSF.Dp"] = dp
                log.time_series["DSF.Bytes"] = b
                log.time_series["DSF.FMn"] = fmn
                log.time_series["DSF.FAv"] = fav
                log.time_series["DSF.FMx"] = fmx
            elif base_mtype == "IMU":
                log.timestamps["IMU[0]"] = t_imu
                log.time_series["IMU[0].GyrX"] = np.zeros_like(t_imu)
            elif base_mtype == "RAW_EXTRA":
                t_ex = np.linspace(10.0, 13.0, 50)
                log.timestamps["RAW_EXTRA"] = t_ex
                log.time_series["RAW_EXTRA.V1"] = np.zeros_like(t_ex)

        log.time_series = LazyTimeSeriesDict(log, loader=loader)
        log.timestamps = LazyTimestampsDict(log, loader=loader)
    else:
        log.timestamps["DSF"] = t_dsf
        log.time_series["DSF.Dp"] = dp
        log.time_series["DSF.Bytes"] = b
        log.time_series["DSF.FMn"] = fmn
        log.time_series["DSF.FAv"] = fav
        log.time_series["DSF.FMx"] = fmx
        log.timestamps["IMU[0]"] = t_imu
        log.time_series["IMU[0].GyrX"] = np.zeros_like(t_imu)
        log.field_tree = {
            "DSF": ["Dp", "Bytes", "FMn", "FAv", "FMx"],
            "IMU[0]": ["GyrX"],
        }
        log.total_log_duration = 3.0

    return log


class TestWriteStatusUI(unittest.TestCase):
    def setUp(self):
        self.window = MainWindow()

    def tearDown(self):
        self.window.close_all_logs()
        self.window.close()

    def test_sidebar_summary_card_and_triggers(self):
        # Empty / no log yet -> button signal still wired
        emitted = []
        self.window.sidebar.open_write_status_requested.connect(lambda: emitted.append(True))
        with patch("uavlogviewer.gui.main_window.QMessageBox.information") as mock_info:
            self.window.sidebar.btn_write_status_detail.click()
            self.window.sidebar.btn_write_status.click()
            self.assertEqual(mock_info.call_count, 2)
        self.assertEqual(len(emitted), 2)

        # Load critical log
        log_crit = _build_dsf_parsed_log(dp_vals=[0, 4, 0, 15], fmn_vals=[8192, 2048, 8192, 512])
        self.window.session.add_log(log_crit, "/fake/flight_crit.bin")
        self.assertIn("異常", self.window.sidebar.lbl_write_status_val.text())
        self.assertIn("19", self.window.sidebar.lbl_write_status_detail.text())

        # Load healthy log and switch active
        log_ok = _build_dsf_parsed_log(
            filename="healthy.bin",
            dp_vals=[0, 0, 0, 0],
            fmn_vals=[8192, 8192, 8192, 8192],
        )
        loaded_ok = self.window.session.add_log(log_ok, "/fake/healthy.bin")
        self.window.session.set_active(loaded_ok.log_id)
        self.assertIn("健康", self.window.sidebar.lbl_write_status_val.text())
        self.assertIn("Dp_sum=0", self.window.sidebar.lbl_write_status_detail.text())

    def test_dialog_tables_scan_all_and_plot_dsf(self):
        log1 = _build_dsf_parsed_log(with_lazy_extra=True)
        chart_store = ChartStore()
        session = LogSession()
        loaded1 = session.add_log(log1, "/fake/flight1.bin")

        log2 = _build_dsf_parsed_log(
            filename="flight2.tlog",
            dp_vals=[0, 0, 0, 0],
            fmn_vals=[9000, 9000, 9000, 9000],
        )
        # Remove DSF from log2 to simulate tlog without DSF
        log2.field_tree.pop("DSF")
        log2.timestamps.pop("DSF")
        for k in [k for k in list(log2.time_series.keys()) if k.startswith("DSF.")]:
            log2.time_series.pop(k)
        loaded2 = session.add_log(log2, "/fake/flight2.tlog")

        dlg = WriteStatusDialog(
            log1,
            chart_store=chart_store,
            log_id=loaded1.log_id,
            session=session,
        )

        # Health badge & drop events (2 events: Dp=4 at 11.0s, Dp=15 at 13.0s)
        self.assertIn("異常", dlg.lbl_health_badge.text())
        self.assertEqual(dlg.drop_table.rowCount(), 2)

        # Min Dp filter
        dlg.spin_min_dp.setValue(10)
        self.assertEqual(dlg.drop_table.rowCount(), 1)
        self.assertEqual(dlg.drop_table.item(0, 1).text(), "15")

        # Hybrid scan: RAW_EXTRA should initially be unscanned, btn_scan_all enabled
        self.assertTrue(dlg.btn_scan_all.isEnabled())
        self.assertEqual(dlg.stream_table.rowCount(), 3)
        dlg.btn_scan_all.click()
        self.assertFalse(dlg.btn_scan_all.isEnabled())

        # Search filter on stream table
        dlg.stream_search_input.setText("IMU")
        self.assertEqual(dlg.stream_table.rowCount(), 1)
        self.assertEqual(dlg.stream_table.item(0, 0).text(), "IMU[0]")
        dlg.stream_search_input.clear()

        # Plot DSF button
        self.assertTrue(dlg.btn_plot_dsf.isEnabled())
        dlg.btn_plot_dsf.click()
        plotted_names = [item.name for item in chart_store.charts[0].expressions]
        self.assertIn("DSF.Dp", plotted_names)
        self.assertIn("DSF.Bytes", plotted_names)
        self.assertIn("DSF.FMn", plotted_names)
        for item in chart_store.charts[0].expressions:
            self.assertEqual(item.log_id, loaded1.log_id)

        # Switch log via selector to flight2 (no DSF)
        idx2 = dlg.cmb_log_selector.findData(loaded2.log_id)
        self.assertGreaterEqual(idx2, 0)
        dlg.cmb_log_selector.setCurrentIndex(idx2)
        self.assertIn("無 DSF", dlg.lbl_health_badge.text())
        self.assertFalse(dlg.btn_plot_dsf.isEnabled())
        self.assertEqual(dlg.drop_table.rowCount(), 0)
        dlg.close()

    def test_main_window_open_write_status_without_log(self):
        with patch("uavlogviewer.gui.main_window.QMessageBox.information") as mock_info:
            self.window.open_write_status_dialog()
            mock_info.assert_called_once()


if __name__ == "__main__":
    unittest.main()
