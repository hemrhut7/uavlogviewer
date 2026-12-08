"""
write_status_dialog.py — Dialog for inspecting DataFlash DSF write health, drop events,
and per-stream segment/sample-rate statistics.

Dependencies: PySide6, write_status, chart_store, log_session.
"""
from __future__ import annotations

from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from uavlogviewer.models.chart_store import ChartStore
from uavlogviewer.models.log_session import LogSession
from uavlogviewer.parsers.base_parser import ParsedLog, format_data_rate
from uavlogviewer.tools.write_status import (
    WriteStatusReport,
    _find_dsf_key,
    analyze_write_status,
)

WRITE_STATUS_STYLE = """
QDialog { background-color: #fafafa; color: #171717; }
QTabWidget::pane {
    border: 1px solid #e5e5e5;
    background: #ffffff;
    border-radius: 6px;
}
QTabBar::tab {
    background: #f1f5f9;
    color: #475569;
    padding: 7px 14px;
    font-weight: bold;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #0d9488;
    border-bottom: 2px solid #0d9488;
}
QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #f8fafc;
    color: #171717;
    gridline-color: #e5e5e5;
    font-size: 12px;
    border: 1px solid #e5e5e5;
}
QHeaderView::section {
    background-color: #0d9488;
    color: #ffffff;
    font-weight: bold;
    font-size: 12px;
    padding: 6px;
    border: none;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #ffffff;
    color: #171717;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 5px 8px;
    font-size: 12px;
}
QPushButton {
    background-color: #0d9488;
    color: #ffffff;
    font-weight: bold;
    border-radius: 4px;
    padding: 6px 14px;
    border: none;
    font-size: 12px;
}
QPushButton:hover { background-color: #0f766e; }
QPushButton:disabled { background-color: #cbd5e1; color: #64748b; }
"""

HEALTH_BADGE_STYLES = {
    "healthy": ("#dcfce7", "#86efac", "#166534"),
    "warning": ("#fef3c7", "#fcd34d", "#92400e"),
    "critical": ("#fee2e2", "#fca5a5", "#991b1b"),
    "unavailable": ("#f1f5f9", "#cbd5e1", "#475569"),
}


def _make_kpi_card(title: str) -> tuple[QFrame, QLabel, QLabel]:
    card = QFrame()
    card.setStyleSheet(
        "QFrame { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 6px; }"
    )
    lay = QVBoxLayout(card)
    lay.setContentsMargins(10, 8, 10, 8)
    lay.setSpacing(3)

    lbl_title = QLabel(title)
    lbl_title.setStyleSheet("color: #64748b; font-size: 11px; font-weight: bold; border: none;")
    lay.addWidget(lbl_title)

    lbl_primary = QLabel("-")
    lbl_primary.setStyleSheet("color: #0f172a; font-size: 15px; font-weight: bold; border: none;")
    lbl_primary.setWordWrap(True)
    lay.addWidget(lbl_primary)

    lbl_sub = QLabel("-")
    lbl_sub.setStyleSheet("color: #64748b; font-size: 11px; border: none;")
    lbl_sub.setWordWrap(True)
    lay.addWidget(lbl_sub)

    return card, lbl_primary, lbl_sub


def _ro_item(text: str, align: int = Qt.AlignLeft | Qt.AlignVCenter) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() ^ Qt.ItemIsEditable)
    item.setTextAlignment(align)
    return item


class WriteStatusDialog(QDialog):
    """Detailed dialog for DSF write health, drop events, and stream segment statistics."""

    def __init__(
        self,
        parsed_log: ParsedLog,
        chart_store: Optional[ChartStore] = None,
        log_id: Optional[int] = None,
        session: Optional[LogSession] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.parsed_log = parsed_log
        self.chart_store = chart_store
        self.log_id = log_id
        self.session = session
        self._scan_all_done = False
        self.report: WriteStatusReport = WriteStatusReport()

        self.setWindowTitle("Log 寫入狀態分析 (Write Status Analysis)")
        self.resize(980, 680)
        self.setStyleSheet(WRITE_STATUS_STYLE)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # 1. Header bar: filename + optional log selector + health badge
        header_bar = QHBoxLayout()
        header_bar.setSpacing(10)

        self.lbl_header = QLabel()
        self.lbl_header.setStyleSheet("font-size: 13px; font-weight: bold; color: #0f172a;")
        header_bar.addWidget(self.lbl_header, stretch=1)

        self.cmb_log_selector = QComboBox()
        self.cmb_log_selector.setMinimumWidth(220)
        if self.session and len(self.session.logs) >= 2:
            for loaded in self.session.logs:
                fn = loaded.parsed.filename if loaded.parsed else loaded.filepath
                self.cmb_log_selector.addItem(f"[{loaded.label}] {fn}", loaded.log_id)
            if self.log_id is not None:
                idx = self.cmb_log_selector.findData(self.log_id)
                if idx >= 0:
                    self.cmb_log_selector.setCurrentIndex(idx)
            self.cmb_log_selector.currentIndexChanged.connect(self._on_log_selected)
            header_bar.addWidget(self.cmb_log_selector)
        else:
            self.cmb_log_selector.setVisible(False)

        self.lbl_health_badge = QLabel("-")
        self.lbl_health_badge.setAlignment(Qt.AlignCenter)
        header_bar.addWidget(self.lbl_health_badge)
        root.addLayout(header_bar)

        self.lbl_health_reason = QLabel("")
        self.lbl_health_reason.setStyleSheet("color: #475569; font-size: 12px;")
        self.lbl_health_reason.setWordWrap(True)
        root.addWidget(self.lbl_health_reason)

        # 2. KPI Cards row
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        card_drops, self.lbl_kpi_drops_val, self.lbl_kpi_drops_sub = _make_kpi_card("掉包統計 (DSF.Dp)")
        card_bytes, self.lbl_kpi_bytes_val, self.lbl_kpi_bytes_sub = _make_kpi_card("寫入吞吐 (DSF.Bytes)")
        card_buf, self.lbl_kpi_buf_val, self.lbl_kpi_buf_sub = _make_kpi_card("剩餘緩衝 (FMn / FAv / FMx)")
        card_cov, self.lbl_kpi_cov_val, self.lbl_kpi_cov_sub = _make_kpi_card("訊息覆蓋與分段")
        for c in (card_drops, card_bytes, card_buf, card_cov):
            kpi_row.addWidget(c, stretch=1)
        root.addLayout(kpi_row)

        # 3. Quick Actions bar
        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)
        self.btn_plot_dsf = QPushButton("一鍵繪製 DSF 趨勢圖")
        self.btn_plot_dsf.clicked.connect(self.plot_dsf_series)
        action_bar.addWidget(self.btn_plot_dsf)

        self.lbl_plot_feedback = QLabel("")
        self.lbl_plot_feedback.setStyleSheet("color: #0f766e; font-size: 12px; font-weight: bold;")
        action_bar.addWidget(self.lbl_plot_feedback)
        action_bar.addStretch()
        root.addLayout(action_bar)

        # 4. Tabs: Stream Stats & Drop Events
        self.tabs = QTabWidget()

        # Tab 0: Stream counts & segment stats
        stream_tab = QWidget()
        stream_lay = QVBoxLayout(stream_tab)
        stream_lay.setContentsMargins(8, 8, 8, 8)
        stream_lay.setSpacing(8)

        stream_ctrl = QHBoxLayout()
        self.stream_search_input = QLineEdit()
        self.stream_search_input.setPlaceholderText("搜尋訊息型別 (例如 IMU, XKF1, BARO, DSF)...")
        self.stream_search_input.textChanged.connect(self._populate_stream_table)
        stream_ctrl.addWidget(self.stream_search_input, stretch=2)

        self.btn_scan_all = QPushButton("掃描全部訊息分段")
        self.btn_scan_all.clicked.connect(self.scan_all_streams)
        stream_ctrl.addWidget(self.btn_scan_all)
        stream_lay.addLayout(stream_ctrl)

        self.stream_table = QTableWidget(0, 8)
        self.stream_table.setHorizontalHeaderLabels([
            "訊息型別", "筆數", "平均頻率", "分段狀態",
            "分段數", "最長分段 fs", "最長分段時長", "最大間隔",
        ])
        self.stream_table.setAlternatingRowColors(True)
        self.stream_table.verticalHeader().setVisible(False)
        self.stream_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.stream_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        stream_lay.addWidget(self.stream_table)
        self.tabs.addTab(stream_tab, "訊息筆數與分段統計")

        # Tab 1: Drop events
        drop_tab = QWidget()
        drop_lay = QVBoxLayout(drop_tab)
        drop_lay.setContentsMargins(8, 8, 8, 8)
        drop_lay.setSpacing(8)

        drop_ctrl = QHBoxLayout()
        drop_ctrl.addWidget(QLabel("最小掉包數篩選 (Dp >=):"))
        self.spin_min_dp = QSpinBox()
        self.spin_min_dp.setRange(1, 1000000)
        self.spin_min_dp.setValue(1)
        self.spin_min_dp.valueChanged.connect(self._populate_drop_table)
        drop_ctrl.addWidget(self.spin_min_dp)

        self.lbl_drop_status = QLabel("")
        self.lbl_drop_status.setStyleSheet("color: #64748b; font-size: 12px;")
        drop_ctrl.addWidget(self.lbl_drop_status)
        drop_ctrl.addStretch()
        drop_lay.addLayout(drop_ctrl)

        self.drop_table = QTableWidget(0, 5)
        self.drop_table.setHorizontalHeaderLabels([
            "時間戳記 (s)", "掉包數 (Dp)", "區間寫入量 (Bytes)",
            "最低剩餘緩衝 (FMn B)", "平均緩衝 (FAv B)",
        ])
        self.drop_table.setAlternatingRowColors(True)
        self.drop_table.verticalHeader().setVisible(False)
        self.drop_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        drop_lay.addWidget(self.drop_table)
        self.tabs.addTab(drop_tab, "DSF 掉包事件清單")

        root.addWidget(self.tabs, stretch=1)

        # 5. Footer
        footer = QHBoxLayout()
        self.lbl_footer_info = QLabel("")
        self.lbl_footer_info.setStyleSheet("color: #64748b; font-size: 11px;")
        footer.addWidget(self.lbl_footer_info)
        footer.addStretch()

        self.btn_close = QPushButton("關閉")
        self.btn_close.clicked.connect(self.accept)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.refresh_report(scan_all=False)

    def _on_log_selected(self, _index: int):
        if not self.session:
            return
        lid = self.cmb_log_selector.currentData()
        loaded = self.session.get(lid)
        if loaded and loaded.parsed:
            self.parsed_log = loaded.parsed
            self.log_id = loaded.log_id
            self._scan_all_done = False
            self.lbl_plot_feedback.setText("")
            self.refresh_report(scan_all=False)

    def refresh_report(self, scan_all: bool = False):
        self.report = analyze_write_status(
            self.parsed_log,
            scan_core=True,
            scan_all=scan_all,
        )
        self._scan_all_done = scan_all or not self.report.has_unscanned_types
        self._update_header_and_kpis()
        self._populate_stream_table()
        self._populate_drop_table()

    def scan_all_streams(self):
        self.refresh_report(scan_all=True)

    def _update_header_and_kpis(self):
        r = self.report
        dsf = r.dsf

        self.lbl_header.setText(
            f"檔案: {r.filename or '-'}  |  類型: {r.log_type.upper() or '-'}  |  總時長: {r.total_log_duration:.1f} s"
        )

        bg, border, fg = HEALTH_BADGE_STYLES.get(
            dsf.health_level, HEALTH_BADGE_STYLES["unavailable"]
        )
        self.lbl_health_badge.setText(f"  {dsf.health_label}  ")
        self.lbl_health_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            "border-radius: 10px; padding: 4px 10px; font-weight: bold; font-size: 12px;"
        )
        self.lbl_health_reason.setText(dsf.health_reason)

        if dsf.available:
            self.lbl_kpi_drops_val.setText(f"{dsf.dp_sum} 筆")
            self.lbl_kpi_drops_sub.setText(
                f"最高單次: {dsf.dp_max} | 異常區間: {dsf.dp_nonzero_rows}/{dsf.rows} ({dsf.dp_nonzero_pct:.1f}%)"
            )
            self.lbl_kpi_bytes_val.setText(f"{dsf.bytes_mean:,.0f} B/period")
            self.lbl_kpi_bytes_sub.setText(
                f"峰值: {dsf.bytes_max:,} B | DSF 時長: {dsf.duration_s:.1f} s"
            )
            if dsf.has_fmn:
                self.lbl_kpi_buf_val.setText(f"FMn: {dsf.fmn_min:,} B")
                self.lbl_kpi_buf_sub.setText(
                    f"FAv: {dsf.fav_mean:,.0f} B | FMx: {dsf.fmx_max:,} B"
                )
            else:
                self.lbl_kpi_buf_val.setText("N/A")
                self.lbl_kpi_buf_sub.setText("未記錄緩衝區欄位")
        else:
            self.lbl_kpi_drops_val.setText("N/A")
            self.lbl_kpi_drops_sub.setText("日誌無 DSF 訊息")
            self.lbl_kpi_bytes_val.setText("N/A")
            self.lbl_kpi_bytes_sub.setText("日誌無 DSF 訊息")
            self.lbl_kpi_buf_val.setText("N/A")
            self.lbl_kpi_buf_sub.setText("日誌無 DSF 訊息")

        self.lbl_kpi_cov_val.setText(f"{r.total_message_types} 種訊息")
        self.lbl_kpi_cov_sub.setText(
            f"總筆數: {r.total_rows:,} | 已掃描分段: {r.analyzed_segment_types}/{r.total_message_types}"
        )

        can_plot = bool(dsf.available and self.chart_store is not None)
        self.btn_plot_dsf.setEnabled(can_plot)

        if r.has_unscanned_types and not self._scan_all_done:
            self.btn_scan_all.setEnabled(True)
            self.btn_scan_all.setText("掃描全部訊息分段")
        else:
            self.btn_scan_all.setEnabled(False)
            self.btn_scan_all.setText("已完成全部訊息掃描")

        self.tabs.setTabText(1, f"DSF 掉包事件清單 ({len(dsf.drop_events)})")
        self.lbl_footer_info.setText(
            f"已分析 {r.analyzed_segment_types}/{r.total_message_types} 種訊息分段；"
            f"核心飛控訊息已自動計算精確取樣率與斷點。"
        )

    def _populate_stream_table(self):
        query = self.stream_search_input.text().strip().upper()
        rows = [
            s for s in self.report.streams
            if not query or query in s.msg_type.upper()
        ]
        self.stream_table.setRowCount(len(rows))
        num_align = Qt.AlignRight | Qt.AlignVCenter

        for r_idx, st in enumerate(rows):
            rate_str = format_data_rate(st.estimated_rate_hz) if st.estimated_rate_hz > 0 else "-"
            status_str = "已分析" if st.segments_analyzed else "未掃描"
            seg_str = str(st.segment_count) if st.segments_analyzed else "-"
            fs_str = format_data_rate(st.longest_fs_hz) if st.segments_analyzed and st.longest_fs_hz > 0 else "-"
            dur_str = f"{st.longest_duration_s:.1f} s" if st.segments_analyzed else "-"
            gap_str = f"{st.max_gap_s:.3f} s" if st.segments_analyzed and st.row_count >= 2 else "-"

            items = [
                _ro_item(st.msg_type),
                _ro_item(f"{st.row_count:,}", num_align),
                _ro_item(rate_str, num_align),
                _ro_item(status_str, Qt.AlignCenter),
                _ro_item(seg_str, num_align),
                _ro_item(fs_str, num_align),
                _ro_item(dur_str, num_align),
                _ro_item(gap_str, num_align),
            ]
            if st.segments_analyzed and st.segment_count > 1:
                items[4].setBackground(QColor("#fef3c7"))
                items[7].setBackground(QColor("#fef3c7"))
            elif not st.segments_analyzed:
                items[3].setForeground(QColor("#64748b"))

            for c_idx, item in enumerate(items):
                self.stream_table.setItem(r_idx, c_idx, item)

    def _populate_drop_table(self):
        events = self.report.dsf.drop_events
        min_dp = self.spin_min_dp.value()
        filtered = [ev for ev in events if ev.dp >= min_dp]

        self.drop_table.setRowCount(len(filtered))
        num_align = Qt.AlignRight | Qt.AlignVCenter

        if not self.report.dsf.available:
            self.lbl_drop_status.setText("日誌中無 DSF 訊息")
        elif not events:
            self.lbl_drop_status.setText("全程無寫入掉包 (Dp == 0)")
        else:
            self.lbl_drop_status.setText(f"顯示 {len(filtered)} / {len(events)} 筆掉包事件")

        for r_idx, ev in enumerate(filtered):
            bytes_str = f"{ev.bytes_written:,}" if ev.bytes_written is not None else "-"
            fmn_str = f"{ev.free_min:,}" if ev.free_min is not None else "-"
            fav_str = f"{ev.free_avg:,.0f}" if ev.free_avg is not None else "-"

            items = [
                _ro_item(f"{ev.time_s:.3f}", num_align),
                _ro_item(str(ev.dp), num_align),
                _ro_item(bytes_str, num_align),
                _ro_item(fmn_str, num_align),
                _ro_item(fav_str, num_align),
            ]
            items[1].setBackground(QColor("#fee2e2"))
            for c_idx, item in enumerate(items):
                self.drop_table.setItem(r_idx, c_idx, item)

    def plot_dsf_series(self):
        if not self.chart_store or not self.report.dsf.available:
            return
        dsf_key = _find_dsf_key(self.parsed_log)
        if not dsf_key:
            return

        # Reuse an empty timeseries chart if available; otherwise add a new chart
        target_idx: Optional[int] = None
        for idx, chart in enumerate(self.chart_store.charts):
            if chart.chart_type == "timeseries" and not chart.expressions:
                target_idx = idx
                break
        if target_idx is None:
            target_idx = self.chart_store.add_chart()

        fields = set(self.parsed_log.field_tree.get(dsf_key, []))
        added: list[str] = []

        candidates = [
            ("Dp", 0),
            ("Bytes", 1),
            ("FMn", 1),
        ]
        for col, axis in candidates:
            full_key = f"{dsf_key}.{col}"
            if col in fields or dict.__contains__(self.parsed_log.time_series, full_key):
                self.chart_store.add_expression(
                    target_idx, full_key, axis=axis, log_id=self.log_id
                )
                added.append(full_key)

        if added:
            self.lbl_plot_feedback.setText(
                f"已加入圖表 {target_idx + 1}: {', '.join(added)}"
            )
