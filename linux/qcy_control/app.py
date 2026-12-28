#!/usr/bin/env python3
"""PyQt6 desktop GUI and System Tray for QCY T13 ANC2 Control on Linux."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import signal
import sys
from typing import Callable

from PyQt6.QtCore import QObject, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .ble_bluez import QcyBluezClient, normalize_mac
from .protocol import (
    CUSTOM_FREQUENCIES,
    PRESETS,
    AncMode,
    EarbudState,
    EqBand,
    EqPreset,
    format_anc_short,
    get_eq_name,
)


BG_COLOR = "#111318"
CARD_COLOR = "#1A1E27"
CARD_BORDER = "#2A3140"
ACCENT = "#FF7A18"
ACCENT_HOVER = "#FF923F"
TEXT_PRIMARY = "#F3F5F8"
TEXT_SECONDARY = "#9AA4B2"
SUCCESS = "#22C55E"
WARN = "#F59E0B"
DANGER = "#EF4444"

STYLESHEET = f"""
QWidget {{
    background-color: {BG_COLOR};
    color: {TEXT_PRIMARY};
    font-family: "Inter", "Noto Sans", "Segoe UI", sans-serif;
    font-size: 13px;
}}
QFrame#Card {{
    background-color: {CARD_COLOR};
    border: 1px solid {CARD_BORDER};
    border-radius: 12px;
}}
QFrame#SubCard {{
    background-color: #141820;
    border: none;
    border-radius: 10px;
}}
QFrame#Card QLabel, QFrame#SubCard QLabel {{
    background-color: transparent;
}}
QLineEdit {{
    background-color: #12151C;
    color: {TEXT_PRIMARY};
    border: 1px solid #2E3648;
    border-radius: 6px;
    padding: 6px 9px;
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 12.5px;
}}
QLineEdit:focus {{
    border-color: {ACCENT};
}}
QPushButton[variant="pill"] {{
    background-color: #232936;
    color: {TEXT_PRIMARY};
    border: 1px solid #333C4E;
    border-radius: 9px;
    padding: 8px 12px;
    font-weight: 600;
}}
QPushButton[variant="pill"]:hover {{
    background-color: #2D3546;
}}
QPushButton[variant="pill"]:disabled {{
    color: #6B7280;
    background-color: #1B202B;
    border-color: #252C3B;
}}
QPushButton[variant="primary"] {{
    background-color: {ACCENT};
    color: #111318;
    border: 1px solid {ACCENT};
    border-radius: 9px;
    padding: 8px 12px;
    font-weight: 700;
}}
QPushButton[variant="primary"]:hover {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}
QPushButton[variant="primary"]:disabled {{
    background-color: #7C4115;
    border-color: #7C4115;
    color: #1F242E;
}}
QPushButton#ToggleSection {{
    background-color: transparent;
    color: {TEXT_PRIMARY};
    border: none;
    text-align: left;
    padding: 2px 0px;
    font-weight: 600;
}}
QPushButton#ToggleSection:hover {{
    color: {ACCENT_HOVER};
}}
QProgressBar {{
    background-color: #252C3B;
    border: none;
    border-radius: 3px;
}}
QProgressBar::chunk {{
    background-color: {SUCCESS};
    border-radius: 3px;
}}
QPlainTextEdit {{
    background-color: #0C0E13;
    color: #A7F3D0;
    border: 1px solid #252C3B;
    border-radius: 6px;
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 11px;
}}
QSlider::groove:vertical {{
    background: #252C3B;
    width: 6px;
    border-radius: 3px;
}}
QSlider::handle:vertical {{
    background: {ACCENT};
    border: 2px solid {TEXT_PRIMARY};
    height: 14px;
    width: 14px;
    margin: 0 -5px;
    border-radius: 8px;
}}
QSlider::add-page:vertical {{
    background: {ACCENT};
    border-radius: 3px;
}}
QScrollArea {{
    border: none;
}}
"""


def load_app_icon(size: int = 64) -> QIcon:
    svg_path = Path(__file__).resolve().parent.parent / "assets" / "qcy-t13-anc2-control.svg"
    if svg_path.exists():
        icon = QIcon(str(svg_path))
        if not icon.isNull():
            return icon
    return create_headphone_icon(size)


def create_headphone_icon(size: int = 64) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    pad = max(2, size // 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor(CARD_COLOR)))
    p.drawEllipse(pad, pad, size - 2 * pad, size - 2 * pad)

    accent_color = QColor(ACCENT)
    stroke = max(2.5, size * 0.095)
    p.setPen(QPen(accent_color, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    arc_rect = QRectF(size * 0.22, size * 0.22, size * 0.56, size * 0.56)
    p.drawArc(arc_rect, 0, 180 * 16)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(accent_color))
    cup_w = size * 0.16
    cup_h = size * 0.31
    cup_y = size * 0.47
    rad = max(2.0, size * 0.06)
    p.drawRoundedRect(QRectF(size * 0.18, cup_y, cup_w, cup_h), rad, rad)
    p.drawRoundedRect(QRectF(size * 0.66, cup_y, cup_w, cup_h), rad, rad)
    p.end()
    return QIcon(pix)


def _set_button_variant(btn: QPushButton, variant: str) -> None:
    if btn.property("variant") != variant:
        btn.setProperty("variant", variant)
        btn.style().unpolish(btn)
        btn.style().polish(btn)


def _make_card(object_name: str = "Card") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName(object_name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 14, 14, 14)
    layout.setSpacing(10)
    return frame, layout


class _ClientBridge(QObject):
    connection_changed = pyqtSignal(bool, str)
    state_updated = pyqtSignal(object)
    log_message = pyqtSignal(str)


class MainWindow(QMainWindow):
    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self._client = QcyBluezClient()
        self._bridge = _ClientBridge()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="QcyBleTask")
        self._exiting = False
        self._last_eq_signature = ""
        self._preset_buttons: dict[int, QPushButton] = {}
        self._eq_sliders: list[tuple[int, QSlider, QLabel]] = []

        self._app_icon = load_app_icon(64)
        self.setWindowTitle("QCY T13 ANC2 Control")
        self.setWindowIcon(self._app_icon)
        self.resize(540, 740)
        self.setMinimumSize(480, 620)

        self._build_ui()
        self._setup_tray()
        self._wire_events()

        if self._client.current_address:
            self._mac_input.setText(self._client.current_address)

        if start_minimized and QSystemTrayIcon.isSystemTrayAvailable():
            QTimer.singleShot(0, self.hide)
        QTimer.singleShot(150, self._connect_clicked)

    def _build_ui(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.setCentralWidget(scroll)

        container = QWidget()
        scroll.setWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        # Header card
        header_card, header_layout = _make_card()
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        logo_lbl = QLabel()
        logo_lbl.setFixedSize(44, 44)
        logo_lbl.setPixmap(self._app_icon.pixmap(44, 44))
        logo_lbl.setStyleSheet("background-color: transparent;")
        top_row.addWidget(logo_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)

        self._device_title = QLabel("QCY T13 ANC2")
        self._device_title.setStyleSheet("font-size: 20px; font-weight: 700;")
        title_col.addWidget(self._device_title)

        status_row = QHBoxLayout()
        status_row.setSpacing(7)
        self._status_dot = QLabel()
        self._status_dot.setFixedSize(9, 9)
        self._set_status_dot(WARN)
        self._status_text = QLabel("Pronto para conectar")
        self._status_text.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12.5px;")
        self._status_text.setWordWrap(True)
        status_row.addWidget(self._status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self._status_text, 1)
        title_col.addLayout(status_row)
        top_row.addLayout(title_col, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._refresh_btn = QPushButton("↻")
        self._refresh_btn.setToolTip("Atualizar status")
        self._refresh_btn.setProperty("variant", "pill")
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setFixedWidth(40)
        self._connect_btn = QPushButton("Conectar")
        self._connect_btn.setProperty("variant", "primary")
        btn_row.addWidget(self._refresh_btn)
        btn_row.addWidget(self._connect_btn)
        top_row.addLayout(btn_row)
        header_layout.addLayout(top_row)

        mac_row = QHBoxLayout()
        mac_row.setSpacing(8)
        mac_lbl = QLabel("BLE MAC:")
        mac_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        self._mac_input = QLineEdit()
        self._mac_input.setPlaceholderText("AA:BB:CC:DD:EE:FF")
        self._mac_input.setToolTip("Opcional: deixe vazio para detecção automática via BLE")
        mac_hint = QLabel("Vazio = auto-detectar")
        mac_hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11.5px;")
        mac_row.addWidget(mac_lbl)
        mac_row.addWidget(self._mac_input, 1)
        mac_row.addWidget(mac_hint)
        header_layout.addLayout(mac_row)
        root.addWidget(header_card)

        # Battery card
        bat_card, bat_layout = _make_card()
        bat_hdr = QHBoxLayout()
        bat_title = QLabel("Bateria")
        bat_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        self._last_update_text = QLabel("")
        self._last_update_text.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11.5px;")
        bat_hdr.addWidget(bat_title)
        bat_hdr.addStretch(1)
        bat_hdr.addWidget(self._last_update_text)
        bat_layout.addLayout(bat_hdr)

        bat_grid = QHBoxLayout()
        bat_grid.setSpacing(10)
        self._left_bat_text, self._left_bat_bar, left_box = self._make_battery_subcard("Esquerdo (L)", SUCCESS)
        self._right_bat_text, self._right_bat_bar, right_box = self._make_battery_subcard("Direito (R)", SUCCESS)
        self._case_bat_text, self._case_bat_bar, case_box = self._make_battery_subcard("Estojo", ACCENT)
        bat_grid.addWidget(left_box, 1)
        bat_grid.addWidget(right_box, 1)
        bat_grid.addWidget(case_box, 1)
        bat_layout.addLayout(bat_grid)
        root.addWidget(bat_card)

        # ANC card
        anc_card, anc_layout = _make_card()
        anc_hdr = QHBoxLayout()
        anc_title = QLabel("Controle de Ruído (ANC)")
        anc_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        self._anc_badge = QLabel("--")
        self._anc_badge.setStyleSheet(f"color: {ACCENT}; font-size: 12px; font-weight: 600;")
        anc_hdr.addWidget(anc_title)
        anc_hdr.addStretch(1)
        anc_hdr.addWidget(self._anc_badge)
        anc_layout.addLayout(anc_hdr)

        anc_btns = QHBoxLayout()
        anc_btns.setSpacing(8)
        self._anc_on_btn = QPushButton("ANC ON")
        self._anc_trans_btn = QPushButton("Transparente")
        self._anc_off_btn = QPushButton("ANC OFF")
        for btn in (self._anc_on_btn, self._anc_trans_btn, self._anc_off_btn):
            btn.setProperty("variant", "pill")
            btn.setEnabled(False)
            anc_btns.addWidget(btn, 1)
        anc_layout.addLayout(anc_btns)
        root.addWidget(anc_card)

        # Extra modes card
        modes_card, modes_layout = _make_card()
        modes_title = QLabel("Modos Extras")
        modes_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        modes_layout.addWidget(modes_title)

        modes_row = QHBoxLayout()
        modes_row.setSpacing(10)
        self._game_btn = QPushButton("Modo Jogo\nDesligado")
        self._sleep_btn = QPushButton("Modo Sono\nDesligado")
        for btn in (self._game_btn, self._sleep_btn):
            btn.setProperty("variant", "pill")
            btn.setEnabled(False)
            btn.setMinimumHeight(52)
            modes_row.addWidget(btn, 1)
        modes_layout.addLayout(modes_row)
        root.addWidget(modes_card)

        # Equalizer card
        eq_card, eq_layout = _make_card()
        eq_hdr = QHBoxLayout()
        eq_title = QLabel("Equalizador (DSP do Fone)")
        eq_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        self._eq_badge = QLabel("--")
        self._eq_badge.setStyleSheet(f"color: {ACCENT}; font-size: 12px; font-weight: 600;")
        eq_hdr.addWidget(eq_title)
        eq_hdr.addStretch(1)
        eq_hdr.addWidget(self._eq_badge)
        eq_layout.addLayout(eq_hdr)

        preset_grid = QGridLayout()
        preset_grid.setSpacing(8)
        for idx, preset in enumerate(PRESETS):
            btn = QPushButton(preset.name)
            btn.setProperty("variant", "pill")
            btn.setEnabled(False)
            btn.clicked.connect(lambda _=False, p=preset: self._on_preset_clicked(p))
            preset_grid.addWidget(btn, idx // 3, idx % 3)
            self._preset_buttons[preset.id] = btn
        eq_layout.addLayout(preset_grid)

        self._eq_toggle_btn = QPushButton("▸ Equalizador Personalizado (9 bandas)")
        self._eq_toggle_btn.setObjectName("ToggleSection")
        self._eq_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        eq_layout.addWidget(self._eq_toggle_btn)

        self._eq_custom_panel = QWidget()
        self._eq_custom_panel.setStyleSheet("background-color: transparent;")
        self._eq_custom_panel.setVisible(False)
        custom_layout = QVBoxLayout(self._eq_custom_panel)
        custom_layout.setContentsMargins(0, 6, 0, 0)
        custom_layout.setSpacing(10)

        sliders_row = QHBoxLayout()
        sliders_row.setSpacing(4)
        for freq in CUSTOM_FREQUENCIES:
            col = QVBoxLayout()
            col.setSpacing(4)
            val_lbl = QLabel("0 dB")
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10.5px;")

            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(-20, 20)  # -10.0 to +10.0 dB in 0.5 dB steps
            slider.setSingleStep(1)
            slider.setPageStep(2)
            slider.setValue(0)
            slider.setMinimumHeight(118)
            slider.valueChanged.connect(lambda v, lbl=val_lbl: lbl.setText(self._fmt_db(v / 2.0)))

            freq_lbl_text = f"{freq / 1000:.1f}k".replace(".0k", "k") if freq >= 1000 else str(freq)
            freq_lbl = QLabel(freq_lbl_text)
            freq_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            freq_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10.5px;")

            col.addWidget(val_lbl)
            col.addWidget(slider, 1, Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(freq_lbl)
            sliders_row.addLayout(col, 1)
            self._eq_sliders.append((freq, slider, val_lbl))

        custom_layout.addLayout(sliders_row)

        eq_actions = QHBoxLayout()
        eq_actions.addStretch(1)
        self._reset_sliders_btn = QPushButton("Zerar")
        self._reset_sliders_btn.setProperty("variant", "pill")
        self._apply_custom_eq_btn = QPushButton("Aplicar EQ Personalizado")
        self._apply_custom_eq_btn.setProperty("variant", "primary")
        self._apply_custom_eq_btn.setEnabled(False)
        eq_actions.addWidget(self._reset_sliders_btn)
        eq_actions.addWidget(self._apply_custom_eq_btn)
        custom_layout.addLayout(eq_actions)
        eq_layout.addWidget(self._eq_custom_panel)
        root.addWidget(eq_card)

        # Debug Log card
        log_card, log_layout = _make_card()
        self._log_toggle_btn = QPushButton("▸ Log de Protocolo BLE (Debug)")
        self._log_toggle_btn.setObjectName("ToggleSection")
        self._log_toggle_btn.setStyleSheet(f"color: {TEXT_SECONDARY}; font-weight: 600; text-align: left;")
        self._log_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        log_layout.addWidget(self._log_toggle_btn)

        self._log_box = QPlainTextEdit()
        self._log_box.setReadOnly(True)
        self._log_box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._log_box.setFixedHeight(140)
        self._log_box.setVisible(False)
        log_layout.addWidget(self._log_box)
        root.addWidget(log_card)

        root.addStretch(1)

    def _make_battery_subcard(self, title: str, initial_color: str) -> tuple[QLabel, QProgressBar, QFrame]:
        card, layout = _make_card("SubCard")
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)
        lbl = QLabel(title)
        lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11.5px;")
        val = QLabel("--")
        val.setStyleSheet("font-size: 22px; font-weight: 700;")
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {initial_color}; border-radius: 3px; }}")
        layout.addWidget(lbl)
        layout.addWidget(val)
        layout.addWidget(bar)
        return val, bar, card

    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(self._app_icon, self)
        self._tray.setToolTip("QCY T13 ANC2 Control")

        menu = QMenu(self)
        act_open = QAction("Abrir janela", self)
        act_open.triggered.connect(self._show_window)
        menu.addAction(act_open)
        menu.addSeparator()

        act_anc_on = QAction("ANC ON", self)
        act_anc_on.triggered.connect(lambda: self._run_ble(lambda: self._client.set_anc_mode(AncMode.ANC_ON)))
        act_trans = QAction("Transparente", self)
        act_trans.triggered.connect(lambda: self._run_ble(lambda: self._client.set_anc_mode(AncMode.TRANSPARENT)))
        act_anc_off = QAction("ANC OFF", self)
        act_anc_off.triggered.connect(lambda: self._run_ble(lambda: self._client.set_anc_mode(AncMode.ANC_OFF)))
        menu.addAction(act_anc_on)
        menu.addAction(act_trans)
        menu.addAction(act_anc_off)
        menu.addSeparator()

        self._tray_game_action = QAction("Modo Jogo", self)
        self._tray_game_action.setCheckable(True)
        self._tray_game_action.triggered.connect(self._toggle_game_mode)
        self._tray_sleep_action = QAction("Modo Sono", self)
        self._tray_sleep_action.setCheckable(True)
        self._tray_sleep_action.triggered.connect(self._toggle_sleep_mode)
        menu.addAction(self._tray_game_action)
        menu.addAction(self._tray_sleep_action)
        menu.addSeparator()

        for preset in PRESETS:
            act = QAction(f"EQ: {preset.name}", self)
            act.triggered.connect(lambda _=False, p=preset: self._on_preset_clicked(p))
            menu.addAction(act)

        menu.addSeparator()
        act_exit = QAction("Sair", self)
        act_exit.triggered.connect(self._exit_app)
        menu.addAction(act_exit)

        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()

    def _wire_events(self) -> None:
        self._client.on_connection_changed = lambda ok, msg: self._bridge.connection_changed.emit(ok, msg)
        self._client.on_state_updated = lambda st: self._bridge.state_updated.emit(deepcopy(st))
        self._client.on_log_message = lambda msg: self._bridge.log_message.emit(msg)

        self._bridge.connection_changed.connect(self._on_connection_changed)
        self._bridge.state_updated.connect(self._on_state_updated)
        self._bridge.log_message.connect(self._on_log_message)

        self._connect_btn.clicked.connect(self._connect_clicked)
        self._refresh_btn.clicked.connect(lambda: self._run_ble(self._client.refresh_now))
        self._anc_on_btn.clicked.connect(lambda: self._run_ble(lambda: self._client.set_anc_mode(AncMode.ANC_ON)))
        self._anc_trans_btn.clicked.connect(lambda: self._run_ble(lambda: self._client.set_anc_mode(AncMode.TRANSPARENT)))
        self._anc_off_btn.clicked.connect(lambda: self._run_ble(lambda: self._client.set_anc_mode(AncMode.ANC_OFF)))
        self._game_btn.clicked.connect(self._toggle_game_mode)
        self._sleep_btn.clicked.connect(self._toggle_sleep_mode)
        self._reset_sliders_btn.clicked.connect(self._reset_sliders)
        self._apply_custom_eq_btn.clicked.connect(self._apply_custom_eq)

        self._eq_toggle_btn.clicked.connect(self._toggle_eq_panel)
        self._log_toggle_btn.clicked.connect(self._toggle_log_panel)

    def _run_ble(self, fn: Callable[[], object], on_done: Callable[[object], None] | None = None) -> None:
        def task() -> None:
            result = fn()
            if on_done is not None:
                QTimer.singleShot(0, lambda: on_done(result))

        self._executor.submit(task)

    def _connect_clicked(self) -> None:
        self._connect_btn.setEnabled(False)
        self._connect_btn.setText("Conectando...")
        self._set_status_dot(WARN)
        self._status_text.setText("Procurando QCY T13 ANC2 via BLE...")
        mac = normalize_mac(self._mac_input.text())

        def finish(ok: object) -> None:
            self._connect_btn.setEnabled(True)
            self._connect_btn.setText("Reconectar" if ok else "Conectar")

        self._run_ble(lambda: self._client.connect(mac), finish)

    def _toggle_game_mode(self) -> None:
        target = not bool(self._client.state.game_mode_enabled)
        self._run_ble(lambda: self._client.set_game_mode(target))

    def _toggle_sleep_mode(self) -> None:
        target = not bool(self._client.state.sleep_mode_enabled)
        self._run_ble(lambda: self._client.set_sleep_mode(target))

    def _on_preset_clicked(self, preset: EqPreset) -> None:
        self._load_bands_into_sliders(preset.bands)
        self._run_ble(lambda: self._client.set_eq_preset(preset))

    def _reset_sliders(self) -> None:
        for _, slider, _ in self._eq_sliders:
            slider.setValue(0)

    def _apply_custom_eq(self) -> None:
        bands = [EqBand(freq, int(round((slider.value() / 2.0) * 100)), 100) for freq, slider, _ in self._eq_sliders]
        max_boost = max(b.gain_centi_db for b in bands)
        pre_gain = -max_boost if max_boost > 0 else 0
        self._run_ble(lambda: self._client.set_custom_eq(pre_gain, bands))

    def _toggle_eq_panel(self) -> None:
        vis = not self._eq_custom_panel.isVisible()
        self._eq_custom_panel.setVisible(vis)
        arrow = "▾" if vis else "▸"
        self._eq_toggle_btn.setText(f"{arrow} Equalizador Personalizado (9 bandas)")

    def _toggle_log_panel(self) -> None:
        vis = not self._log_box.isVisible()
        self._log_box.setVisible(vis)
        arrow = "▾" if vis else "▸"
        self._log_toggle_btn.setText(f"{arrow} Log de Protocolo BLE (Debug)")

    def _set_status_dot(self, color: str) -> None:
        self._status_dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")

    def _on_connection_changed(self, connected: bool, message: str) -> None:
        self._set_status_dot(SUCCESS if connected else DANGER)
        self._status_text.setText(message)
        self._connect_btn.setText("Reconectar" if connected else "Conectar")

        for widget in (
            self._refresh_btn,
            self._anc_on_btn,
            self._anc_trans_btn,
            self._anc_off_btn,
            self._game_btn,
            self._sleep_btn,
            self._apply_custom_eq_btn,
        ):
            widget.setEnabled(connected)

        for btn in self._preset_buttons.values():
            btn.setEnabled(connected)

        if connected and self._client.current_address:
            self._mac_input.setText(self._client.current_address)

    def _on_state_updated(self, state: EarbudState) -> None:
        self._device_title.setText(state.device_name)
        self._last_update_text.setText(
            "" if state.last_updated is None else f"Atualizado {state.last_updated.strftime('%H:%M:%S')}"
        )

        self._update_battery_card(self._left_bat_text, self._left_bat_bar, state.left_battery, state.left_charging)
        self._update_battery_card(self._right_bat_text, self._right_bat_bar, state.right_battery, state.right_charging)
        self._update_battery_card(self._case_bat_text, self._case_bat_bar, state.case_battery, state.case_charging)

        self._highlight_anc(state.anc_mode)
        self._highlight_extra_modes(state.game_mode_enabled, state.sleep_mode_enabled)
        self._highlight_eq(state.active_eq_id)

        if state.active_eq_bands:
            sig = f"{state.active_eq_id}:" + ",".join(f"{b.frequency_hz}={b.gain_centi_db}" for b in state.active_eq_bands)
            if sig != self._last_eq_signature:
                self._last_eq_signature = sig
                self._load_bands_into_sliders(state.active_eq_bands)

        l_str = "--" if state.left_battery is None else f"{state.left_battery}%"
        r_str = "--" if state.right_battery is None else f"{state.right_battery}%"
        anc_short = "Transp." if state.anc_mode == AncMode.TRANSPARENT else format_anc_short(state.anc_mode)
        self._tray.setToolTip(f"QCY T13 ANC2 | L:{l_str} R:{r_str} | {anc_short}")

    def _update_battery_card(self, text: QLabel, bar: QProgressBar, pct: int | None, charging: bool) -> None:
        if pct is None:
            text.setText("--")
            bar.setValue(0)
            return
        text.setText(f"{pct}% ⚡" if charging else f"{pct}%")
        bar.setValue(pct)
        color = DANGER if pct <= 20 else (WARN if pct <= 40 else SUCCESS)
        bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {color}; border-radius: 3px; }}")

    def _highlight_anc(self, mode: AncMode) -> None:
        _set_button_variant(self._anc_on_btn, "primary" if mode == AncMode.ANC_ON else "pill")
        _set_button_variant(self._anc_trans_btn, "primary" if mode == AncMode.TRANSPARENT else "pill")
        _set_button_variant(self._anc_off_btn, "primary" if mode == AncMode.ANC_OFF else "pill")
        self._anc_badge.setText(format_anc_short(mode))

    def _highlight_extra_modes(self, game_on: bool | None, sleep_on: bool | None) -> None:
        g = game_on is True
        s = sleep_on is True
        _set_button_variant(self._game_btn, "primary" if g else "pill")
        game_sub = "--" if game_on is None else ("Ativo (Baixa Latência)" if g else "Desligado")
        self._game_btn.setText(f"Modo Jogo\n{game_sub}")

        _set_button_variant(self._sleep_btn, "primary" if s else "pill")
        sleep_sub = "--" if sleep_on is None else ("Ativo (Toques bloqueados)" if s else "Desligado")
        self._sleep_btn.setText(f"Modo Sono\n{sleep_sub}")

        self._tray_game_action.setChecked(g)
        self._tray_sleep_action.setChecked(s)

    def _highlight_eq(self, active_id: int) -> None:
        for pid, btn in self._preset_buttons.items():
            _set_button_variant(btn, "primary" if pid == active_id else "pill")
        self._eq_badge.setText("--" if active_id == 0 else get_eq_name(active_id))

    def _load_bands_into_sliders(self, bands: list[EqBand] | tuple[EqBand, ...]) -> None:
        for freq, slider, _ in self._eq_sliders:
            tol = max(15.0, freq * 0.15)
            match = next((b for b in bands if abs(b.frequency_hz - freq) <= tol), None)
            if match is not None:
                db = max(-10.0, min(10.0, round((match.gain_centi_db / 100.0) * 2.0) / 2.0))
                slider.setValue(int(round(db * 2.0)))
            else:
                slider.setValue(0)

    def _on_log_message(self, msg: str) -> None:
        doc = self._log_box.document()
        if doc.blockCount() > 300:
            txt = self._log_box.toPlainText()
            self._log_box.setPlainText(txt[-6000:])
        self._log_box.appendPlainText(msg)

    @staticmethod
    def _fmt_db(db: float) -> str:
        if abs(db) < 0.05:
            return "0 dB"
        return f"{db:+.1f} dB"

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if not self._exiting and QSystemTrayIcon.isSystemTrayAvailable() and self._tray.isVisible():
            event.ignore()
            self.hide()
            self._tray.showMessage(
                "QCY T13 ANC2 Control",
                "Continua rodando na bandeja do sistema.",
                QSystemTrayIcon.MessageIcon.NoIcon,
                1500,
            )
            return
        self._shutdown()
        event.accept()

    def _exit_app(self) -> None:
        self._exiting = True
        self._shutdown()
        QApplication.quit()

    def _shutdown(self) -> None:
        self._tray.hide()
        self._client.close()
        self._executor.shutdown(wait=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="QCY T13 ANC2 Control (Linux)")
    parser.add_argument("--minimized", action="store_true", help="Inicia minimizado na bandeja do sistema")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setApplicationName("QCY T13 ANC2 Control")
    app.setDesktopFileName("qcy-t13-anc2-control")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLESHEET)

    window = MainWindow(start_minimized=args.minimized)
    if not args.minimized:
        window.show()

    signal.signal(signal.SIGINT, lambda *_: window._exit_app())
    heartbeat = QTimer()
    heartbeat.start(500)
    heartbeat.timeout.connect(lambda: None)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
