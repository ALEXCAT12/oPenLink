# SPDX-License-Identifier: GPL-3.0-only
"""Interfaz de oPenLink (PySide6) con bandeja del sistema."""
from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton,
    QPlainTextEdit, QScrollArea, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QSystemTrayIcon,
)

from . import APP_NAME, __version__
from . import apps as app_detector
from . import config as cfg
from .adb import active_window, monitors
from .daemon import Daemon

ACCENT = "#4b7dff"      # azul ArtCraft
ORANGE = "#ffb020"      # acento naranja ArtCraft


def make_icon(size: int = 128) -> QIcon:
    # Icono con Tux generado para el AppImage.
    for candidate in (
        Path(__file__).with_name("penlink.png"),
        Path.home() / "penlink/dist/penlink.png",
    ):
        if candidate.is_file():
            return QIcon(str(candidate))
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#101418"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, size - 4, size - 4, size * 0.22, size * 0.22)
    pen = QPen(QColor(ACCENT), max(2, size * 0.06), Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(int(size * 0.30), int(size * 0.76), int(size * 0.70), int(size * 0.24))
    p.setBrush(QColor(ACCENT))
    p.setPen(Qt.NoPen)
    p.drawEllipse(int(size * 0.66), int(size * 0.19), int(size * 0.13), int(size * 0.13))
    p.drawEllipse(int(size * 0.22), int(size * 0.68), int(size * 0.13), int(size * 0.13))
    p.end()
    return QIcon(pix)


class AddAppDialog(QDialog):
    def __init__(self, parent=None, name: str = "", match: str = "",
                 gamma: float = 1.0, command: str = "", mode=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Anadir aplicacion")
        self.setMinimumWidth(480)
        form = QFormLayout(self)
        self.name = QLineEdit(name)
        self.match = QLineEdit(match)
        self.match.setPlaceholderText("parte del nombre de la ventana (clase)")
        self.command = QLineEdit(command)
        self.command.setPlaceholderText("krita   (comando para abrirla)")
        self.gamma = QDoubleSpinBox()
        self.gamma.setRange(0.30, 2.50)
        self.gamma.setSingleStep(0.05)
        self.gamma.setDecimals(2)
        self.gamma.setValue(gamma)
        self.gamma.setToolTip(
            "Curva de presion: <1 mas sensible al toque suave, >1 mas firme")
        self.mode = QComboBox()
        self.mode.addItem("Usar modo global", None)
        self.mode.addItem("Pantalla negra (tableta)", "black")
        self.mode.addItem("Espejo (duplicar)", "mirror")
        idx = self.mode.findData(mode)
        if idx >= 0:
            self.mode.setCurrentIndex(idx)
        form.addRow("Nombre", self.name)
        form.addRow("Coincidencia", self.match)
        form.addRow("Comando", self.command)
        form.addRow("Curva de presion", self.gamma)
        form.addRow("Modo al abrir", self.mode)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> tuple[str, str, float, str, str | None]:
        return (self.name.text().strip(), self.match.text().strip(),
                self.gamma.value(), self.command.text().strip(),
                self.mode.currentData())


class MainWindow(QMainWindow):
    log_signal = Signal(str)

    def __init__(self, store: cfg.Store, daemon: Daemon) -> None:
        super().__init__()
        self.store = store
        self.daemon = daemon
        self._quitting = False
        self._tray_tip_shown = False
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(make_icon())
        self.resize(980, 760)
        self._build_ui()
        self._load_settings()
        self._refresh_profiles()
        self._refresh_launcher()
        self.log_signal.connect(self._append_log)
        self.daemon._log = lambda msg: (self.log_signal.emit(msg),
                                        print(msg, flush=True))

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(700)
        self._tick()

    # --------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 10, 14, 8)
        root.setSpacing(8)

        # ---- barra superior estilo ArtCraft
        bar = QHBoxLayout()
        bar.setSpacing(10)
        logo = QLabel("oPenLink")
        logo.setStyleSheet("font-size:20px;font-weight:800;color:#4b7dff;")
        sub = QLabel("tablet Huawei como tableta grafica por USB")
        sub.setStyleSheet("color:#7f8c9c;font-size:12px;")
        bar.addWidget(logo)
        bar.addWidget(sub)

        self.tab_buttons = {}
        for key, label in (("apps", "Apps"), ("settings", "Ajustes"),
                           ("profiles", "Perfiles"), ("logs", "Logs")):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setStyleSheet(
                "QPushButton{padding:6px 12px;border-radius:6px;}"
                "QPushButton:checked{background:#4b7dff;color:#fff;border:none;}")
            btn.clicked.connect(lambda _, k=key: self._show_tab(k))
            self.tab_buttons[key] = btn
            bar.addWidget(btn)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar apps...   Ctrl+K")
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(self._refresh_launcher)
        bar.addWidget(self.search, 1)
        self.start_btn = QPushButton("Abrir en tablet")
        self.start_btn.setStyleSheet(
            f"QPushButton{{background:{ACCENT};color:#fff;border-radius:8px;"
            "padding:7px 14px;font-weight:700;}")
        self.stop_btn = QPushButton("Detener")
        self.install_btn = QPushButton("Instalar APK...")
        self.restart_btn = QPushButton("Reiniciar video")
        for btn in (self.start_btn, self.stop_btn, self.install_btn,
                    self.restart_btn):
            btn.setMinimumHeight(34)
            bar.addWidget(btn)
        root.addLayout(bar)

        # ---- paginas
        self.stack = QStackedWidget()

        # Apps: cuadricula de tarjetas
        apps_page = QWidget()
        apps_layout = QVBoxLayout(apps_page)
        apps_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        grid_holder = QWidget()
        self.apps_grid = QGridLayout(grid_holder)
        self.apps_grid.setAlignment(Qt.AlignTop)
        scroll.setWidget(grid_holder)
        apps_layout.addWidget(scroll)
        apps_footer = QHBoxLayout()
        add_manual = QPushButton("Añadir a mano...")
        add_current = QPushButton("Anadir app activa")
        apps_footer.addWidget(add_manual)
        apps_footer.addWidget(add_current)
        apps_footer.addStretch(1)
        apps_layout.addLayout(apps_footer)
        add_manual.clicked.connect(self._add_manual)
        add_current.clicked.connect(self._add_current)

        # Ajustes
        settings_page = QWidget()
        settings = QGroupBox("Ajustes")
        form = QGridLayout(settings)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        self.fps = QComboBox()
        for value in (30, 45, 60, 90, 120):
            self.fps.addItem(f"{value} fps", value)
        self.qp = QSpinBox()
        self.qp.setRange(16, 40)
        self.qp.setToolTip("Menor = mas calidad y ancho de banda")
        self.encoder = QComboBox()
        self.encoder.addItem("Auto (VAAPI)", "auto")
        self.encoder.addItem("VAAPI (GPU)", "vaapi")
        self.encoder.addItem("x264 (CPU)", "x264")
        self.output = QComboBox()
        self.output.addItem("Pantalla enfocada", None)
        for mon in monitors():
            name = mon.get("name")
            self.output.addItem(f"{name} {mon.get('width')}x{mon.get('height')}", name)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Pantalla negra (tableta grafica)", "black")
        self.mode_combo.addItem("Espejo (duplicar pantalla)", "mirror")
        self.auto_launch = QCheckBox("Abrir la app al conectar")
        self.auto_start = QCheckBox("Iniciar con el sistema")
        self.app_switch = QCheckBox("Perfiles segun la app activa")
        self.idle_stop = QSpinBox()
        self.idle_stop.setRange(0, 600)
        self.idle_stop.setSuffix(" s")
        pairs = [
            ("Modo", self.mode_combo), ("Fotogramas", self.fps),
            ("Calidad (QP)", self.qp), ("Codificador", self.encoder),
            ("Pantalla", self.output), ("Apagar video sin uso", self.idle_stop),
            ("", self.auto_launch), ("", self.auto_start), ("", self.app_switch),
        ]
        for i, (text, widget) in enumerate(pairs):
            row, col = divmod(i, 3)
            if text:
                form.addWidget(QLabel(text), row, col * 2)
                form.addWidget(widget, row, col * 2 + 1)
            else:
                form.addWidget(widget, row, col * 2, 1, 2)
        outer = QVBoxLayout(settings_page)
        outer.addWidget(settings)
        outer.addStretch(1)

        # Perfiles
        profiles_page = QWidget()
        prof_layout = QVBoxLayout(profiles_page)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Activa", "Aplicacion", "Coincidencia", "Curva", "Modo", "Comando"])
        for col in (0, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.ResizeToContents)
        for col in (1, 2, 5):
            self.table.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.itemChanged.connect(self._profile_toggled)
        self.table.doubleClicked.connect(self._edit_profile)
        prof_layout.addWidget(self.table)
        row = QHBoxLayout()
        edit_btn = QPushButton("Editar")
        remove_btn = QPushButton("Quitar")
        row.addWidget(edit_btn)
        row.addWidget(remove_btn)
        row.addStretch(1)
        prof_layout.addLayout(row)
        edit_btn.clicked.connect(self._edit_profile)
        remove_btn.clicked.connect(self._remove_profile)

        # Logs
        logs_page = QWidget()
        logs_layout = QVBoxLayout(logs_page)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(400)
        self.log_view.setStyleSheet(
            "background:#0f1318;border:1px solid #2a3a66;border-radius:10px;"
            "color:#9fb0c0;font-family:monospace;font-size:12px;")
        logs_layout.addWidget(self.log_view)

        for page in (apps_page, settings_page, profiles_page, logs_page):
            self.stack.addWidget(page)
        root.addWidget(self.stack, 1)

        # ---- barra inferior de estado
        footer = QHBoxLayout()
        self.phase_badge = QLabel("iniciando")
        self.phase_badge.setMinimumWidth(150)
        self.phase_badge.setStyleSheet(
            "background:#1e2a4a;color:#cfd8e3;border-radius:6px;padding:4px 10px;"
            "font-weight:600;")
        self.dev_label = QLabel("Tablet: buscando...")
        self.res_label = QLabel("Pantalla: -")
        self.fps_label = QLabel("Video: -")
        self.pen_label = QLabel("Lapiz: -")
        self.app_label = QLabel("Perfil: -")
        self.battery_label = QLabel("Bateria: -")
        for lab in (self.dev_label, self.res_label, self.fps_label,
                    self.pen_label, self.app_label, self.battery_label):
            lab.setStyleSheet("color:#8a96a3;font-size:12px;")
        for widget in (self.phase_badge, self.dev_label, self.res_label,
                       self.fps_label, self.pen_label, self.app_label,
                       self.battery_label):
            footer.addWidget(widget)
        root.addLayout(footer)

        self.start_btn.clicked.connect(self._start_clicked)
        self.stop_btn.clicked.connect(self.daemon.stop_app)
        self.install_btn.clicked.connect(self._install_apk)
        self.restart_btn.clicked.connect(self.daemon.restart_encoder)
        for widget in (self.fps, self.encoder, self.output, self.mode_combo):
            widget.currentIndexChanged.connect(self._save_settings)
        self.qp.valueChanged.connect(self._save_settings)
        self.idle_stop.valueChanged.connect(self._save_settings)
        for box in (self.auto_launch, self.auto_start, self.app_switch):
            box.toggled.connect(self._save_settings)

        # ---- bandeja
        self.tray = QSystemTrayIcon(make_icon(), self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        show = QAction("Mostrar oPenLink", self)
        show.triggered.connect(self._show)
        self.tray_start = QAction("Abrir en la tablet", self)
        self.tray_start.triggered.connect(self._start_clicked)
        self.tray_stop = QAction("Detener app", self)
        self.tray_stop.triggered.connect(self.daemon.stop_app)
        quit_action = QAction("Salir", self)
        quit_action.triggered.connect(self._quit)
        menu.addAction(show)
        menu.addSeparator()
        menu.addAction(self.tray_start)
        menu.addAction(self.tray_stop)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._show() if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self._show_tab("apps")

    def _show_tab(self, key: str) -> None:
        pages = {"apps": 0, "settings": 1, "profiles": 2, "logs": 3}
        self.stack.setCurrentIndex(pages.get(key, 0))
        for name, btn in self.tab_buttons.items():
            btn.setChecked(name == key)

    # ------------------------------------------------------------------ ajustes
    def _load_settings(self) -> None:
        # Evita que los valores iniciales disparen _save_settings y sobrescriban
        # la configuracion con los valores por defecto de los widgets.
        self._loading = True
        def set_combo(combo: QComboBox, value) -> None:
            idx = combo.findData(value)
            if idx >= 0:
                combo.setCurrentIndex(idx)

        set_combo(self.mode_combo, self.store.get("mode", "black"))
        set_combo(self.fps, int(self.store.get("fps", 60)))
        set_combo(self.encoder, self.store.get("encoder", "auto"))
        set_combo(self.output, self.store.get("output"))
        self.qp.setValue(int(self.store.get("qp", 26)))
        self.idle_stop.setValue(int(self.store.get("idle_stop", 20)))
        self.auto_launch.setChecked(bool(self.store.get("auto_launch", True)))
        self.auto_start.setChecked(bool(self.store.get("auto_start", False)))
        self.app_switch.setChecked(bool(self.store.get("app_switch", True)))
        self._loading = False

    def _save_settings(self) -> None:
        if getattr(self, "_loading", False):
            return
        mode = self.mode_combo.currentData()
        if mode != self.daemon.mode:
            self.daemon.set_mode(mode)
        self.store.set("fps", self.fps.currentData())
        self.store.set("qp", self.qp.value())
        self.store.set("encoder", self.encoder.currentData())
        self.store.set("output", self.output.currentData())
        self.store.set("idle_stop", self.idle_stop.value())
        self.store.set("auto_launch", self.auto_launch.isChecked())
        self.store.set("auto_start", self.auto_start.isChecked())
        self.store.set("app_switch", self.app_switch.isChecked())
        self._update_autostart(self.auto_start.isChecked())
        # reiniciar video si cambia algo que afecta al codificador
        if self.daemon.encoder and self.daemon.encoder.running:
            self.store.set("_restart", True)
            self.daemon.restart_encoder()

    def _update_autostart(self, enabled: bool) -> None:
        path = Path.home() / ".config/autostart/penlink.desktop"
        if not enabled:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return
        appimage = os.environ.get("APPIMAGE")
        if appimage:
            command = f'"{appimage}" --tray'
        else:
            root = Path(__file__).resolve().parent.parent
            command = f'env PYTHONPATH="{root}" "{sys.executable}" -m penlink --tray'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "[Desktop Entry]\nType=Application\nName=oPenLink\n"
            f"Exec={command}\nX-GNOME-Autostart-enabled=true\n"
            "Icon=penlink\nTerminal=false\n", encoding="utf-8")

    # ------------------------------------------------------------------ lanzador
    def _install_apk(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Elegir oPenLink.apk", str(Path.home()),
            "APK (*.apk);;Todos los archivos (*)")
        if path:
            self.daemon.install_apk(path)

    def _refresh_launcher(self) -> None:
        while self.apps_grid.count():
            item = self.apps_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        needle = self.search.text().strip().lower()
        items = [a for a in app_detector.installed_apps()
                 if not needle or needle in a["name"].lower()
                 or needle in a["exec"].lower()]
        if not items:
            label = QLabel("No encontré apps gráficas conocidas.")
            label.setStyleSheet("color:#7f8c9c;padding:18px;")
            self.apps_grid.addWidget(label, 0, 0, 1, 3)
            return
        for i, app in enumerate(items):
            self.apps_grid.addWidget(self._make_app_card(app), i // 3, i % 3)

    def _make_app_card(self, app: dict) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            "QFrame{background:rgba(24,29,38,190);border:1px solid #2a3a66;"
            "border-radius:12px;}")
        card.setMinimumSize(300, 165)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        icon = QLabel(app["name"][:1].upper())
        icon.setFixedSize(40, 40)
        icon.setAlignment(Qt.AlignCenter)
        found = QIcon.fromTheme(app.get("icon", ""))
        if not found.isNull():
            icon.setPixmap(found.pixmap(40, 40))
        icon.setStyleSheet(
            f"background:{ACCENT};color:#fff;border-radius:8px;"
            "font-size:18px;font-weight:800;")
        name = QLabel(app["name"])
        name.setStyleSheet("font-size:15px;font-weight:700;color:#e6edf3;")
        desc = QLabel("By ArtCraft · app instalada")
        desc.setStyleSheet("color:#7f8c9c;font-size:11px;")
        top.addWidget(icon)
        labels = QVBoxLayout()
        labels.addWidget(name)
        labels.addWidget(desc)
        top.addLayout(labels, 1)
        layout.addLayout(top)

        info = QLabel(app["exec"])
        info.setStyleSheet("color:#9fb0c0;font-size:12px;")
        layout.addWidget(info)
        layout.addStretch(1)

        bottom = QHBoxLayout()
        version = QLabel("v1.0 · listo" if app["slug"] in self.store.profiles
                         else "sin perfil")
        version.setStyleSheet("color:#7f8c9c;font-size:11px;")
        open_btn = QPushButton("Abrir")
        open_btn.setStyleSheet(
            f"QPushButton{{background:{ACCENT};color:#fff;border-radius:6px;}}")
        open_btn.clicked.connect(lambda: self._open_launcher_app(app))
        add_btn = QPushButton("+")
        add_btn.setFixedWidth(34)
        add_btn.setToolTip("Añadir perfil")
        add_btn.clicked.connect(lambda: self._add_launcher_app(app))
        bottom.addWidget(version, 1)
        bottom.addWidget(open_btn)
        bottom.addWidget(add_btn)
        layout.addLayout(bottom)
        return card

    def _selected_launcher_item(self) -> dict | None:
        return getattr(self, "_selected_item", None)

    def _open_launcher_app(self, item: dict | None = None) -> None:
        if item is None:
            item = self._selected_launcher_item()
        if not item:
            QMessageBox.information(self, "oPenLink", "Selecciona una app de la lista.")
            return
        profile = self.store.profiles.get(item["slug"], {})
        if profile.get("enabled", True):
            self.daemon.window_class = ", ".join(profile.get("match", []))
            mode = profile.get("mode")
            if mode in cfg.MODES:
                self.daemon.set_mode(mode)
                idx = self.mode_combo.findData(mode)
                if idx >= 0:
                    self.mode_combo.setCurrentIndex(idx)
            self.daemon.log(f"lanzando {item['name']} con su perfil")
        ok, err = app_detector.launch(item["exec"])
        if not ok:
            QMessageBox.warning(self, "oPenLink", f"No pude abrir la app: {err}")

    def _add_launcher_app(self, item: dict | None = None) -> None:
        if item is None:
            item = self._selected_launcher_item()
        if not item:
            QMessageBox.information(self, "oPenLink", "Selecciona una app de la lista.")
            return
        dialog = AddAppDialog(
            self, name=item["name"], match=", ".join(item["match"]),
            command=item["exec"], gamma=1.0)
        if dialog.exec() != QDialog.Accepted:
            return
        name, match, gamma, command, mode = dialog.values()
        if not name or not match:
            return
        self.store.upsert_profile(item["slug"], {
            "name": name,
            "match": [m.strip() for m in match.split(",") if m.strip()],
            "gamma": gamma, "command": command, "mode": mode, "enabled": True,
        })
        self._refresh_profiles()
        self._refresh_launcher()

    # ------------------------------------------------------------------ perfiles
    def _refresh_profiles(self) -> None:
        self.table.blockSignals(True)
        profiles = self.store.profiles
        self.table.setRowCount(len(profiles))
        for row, (slug, prof) in enumerate(sorted(
                profiles.items(), key=lambda kv: kv[1].get("name", kv[0]).lower())):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            check.setCheckState(Qt.Checked if prof.get("enabled", True) else Qt.Unchecked)
            check.setData(Qt.UserRole, slug)
            self.table.setItem(row, 0, check)
            name = QTableWidgetItem(prof.get("name", slug))
            name.setData(Qt.UserRole, slug)
            self.table.setItem(row, 1, name)
            self.table.setItem(row, 2, QTableWidgetItem(", ".join(prof.get("match", []))))
            self.table.setItem(row, 3, QTableWidgetItem(f"{prof.get('gamma', 1.0):.2f}"))
            mode = prof.get("mode")
            self.table.setItem(row, 4, QTableWidgetItem(
                "negro" if mode == "black" else "espejo" if mode == "mirror" else "global"))
            self.table.setItem(row, 5, QTableWidgetItem(prof.get("exec", "")))
        self.table.blockSignals(False)

    def _profile_toggled(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        slug = item.data(Qt.UserRole)
        prof = self.store.profiles.get(slug)
        if prof:
            prof["enabled"] = item.checkState() == Qt.Checked
            self.store.upsert_profile(slug, prof)

    def _selected_slug(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 1) or self.table.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def _add_current(self) -> None:
        win = active_window() or {}
        cls = str(win.get("class", "") or "")
        title = str(win.get("title", "") or "")
        if not cls:
            QMessageBox.information(self, "oPenLink",
                                    "No pude leer la ventana activa de Hyprland.")
            return
        dialog = AddAppDialog(self, name=title.split(" - ")[0][:40] or cls,
                              match=cls, gamma=1.0)
        if dialog.exec() != QDialog.Accepted:
            return
        name, match, gamma, command, mode = dialog.values()
        if not name or not match:
            return
        slug = self._slug(match)
        self.store.upsert_profile(slug, {
            "name": name, "match": [match], "gamma": gamma,
            "exec": command, "mode": mode, "enabled": True})
        self._refresh_profiles()
        self._refresh_launcher()

    def _add_manual(self) -> None:
        dialog = AddAppDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        name, match, gamma, command, mode = dialog.values()
        if not name or not match:
            return
        slug = self._slug(match)
        self.store.upsert_profile(slug, {
            "name": name, "match": [match], "gamma": gamma,
            "exec": command, "mode": mode, "enabled": True})
        self._refresh_profiles()
        self._refresh_launcher()

    def _edit_profile(self) -> None:
        slug = self._selected_slug()
        if not slug or slug not in self.store.profiles:
            return
        prof = self.store.profiles[slug]
        dialog = AddAppDialog(self, name=prof.get("name", slug),
                              match=", ".join(prof.get("match", [])),
                              gamma=float(prof.get("gamma", 1.0)),
                              command=prof.get("exec", ""),
                              mode=prof.get("mode"))
        if dialog.exec() != QDialog.Accepted:
            return
        name, match, gamma, command, mode = dialog.values()
        if not name or not match:
            return
        self.store.upsert_profile(slug, {
            "name": name, "match": [m.strip() for m in match.split(",") if m.strip()],
            "gamma": gamma, "exec": command, "mode": mode,
            "enabled": prof.get("enabled", True)})
        self._refresh_profiles()
        self._refresh_launcher()

    def _remove_profile(self) -> None:
        slug = self._selected_slug()
        if not slug:
            return
        if QMessageBox.question(self, "oPenLink", f"¿Quitar el perfil {slug}?") \
                != QMessageBox.Yes:
            return
        self.store.delete_profile(slug)
        self._refresh_profiles()
        self._refresh_launcher()

    @staticmethod
    def _slug(text: str) -> str:
        slug = "".join(ch if ch.isalnum() else "-" for ch in text.lower())
        return "-".join(part for part in slug.split("-") if part)[:40] or "app"

    # -------------------------------------------------------------------- timer
    def _tick(self) -> None:
        st = self.daemon.status()
        if not st["adb_ok"]:
            self.phase_badge.setText("sin adb")
            self.phase_badge.setStyleSheet(
                "background:#4a2020;color:#ffb4b4;border-radius:9px;padding:6px 12px;")
        else:
            label = {
                "waiting": "esperando tablet", "connected": "conectada",
                "asleep": "tablet dormida", "mirroring": "espejo activo",
                "pen": "lapiz activo", "error": "error", "stopped": "detenido",
                "starting": "iniciando",
            }.get(st["phase"], st["phase"])
            if st["mode"] == "black" and st["phase"] in ("pen", "mirroring"):
                label = "negro · lapiz activo"
            color = "#1f3a2d" if st["phase"] in ("mirroring", "pen") else "#222a32"
            fg = "#7ee2a8" if st["phase"] in ("mirroring", "pen") else "#cfd8e3"
            self.phase_badge.setText(label)
            self.phase_badge.setStyleSheet(
                f"background:{color};color:{fg};border-radius:9px;padding:6px 12px;"
                "font-weight:600;")

        if st["serial"]:
            model = st["model"] or st["serial"]
            self.dev_label.setText(f"Tablet: {model}")
        elif st["adb_ok"]:
            self.dev_label.setText("Tablet: buscando...")
        else:
            self.dev_label.setText(f"Tablet: {st['adb_error']}")
        self.res_label.setText(f"Pantalla: {st['resolution']} ({st['geometry']})")
        if st["mode"] == "black":
            self.fps_label.setText("Video: desactivado (modo pantalla negra)")
        else:
            self.fps_label.setText(
                f"Video: {st['video_fps']:.0f} fps · {st['video_mbps']:.1f} Mbps"
                f" · {st['encoder'] or '-'}")
        self.pen_label.setText(
            f"Lapiz: {st['pen_hz']:.0f} Hz" if st["pen_connected"]
            else "Lapiz: desconectado")
        if getattr(self, "_show_requested", False):
            self._show_requested = False
            self._show()

        if st["profile_name"]:
            self.app_label.setText(f"Perfil: {st['profile_name']}")
        else:
            self.app_label.setText(f"Perfil: general ({st['window_class'][:24] or '-'})")
        self.battery_label.setText(
            f"Bateria: {st['battery']}%" if st["battery"] is not None else "Bateria: -")

        self.start_btn.setEnabled(bool(st["serial"]))
        self.stop_btn.setEnabled(bool(st["serial"]))
        self.install_btn.setEnabled(bool(st["serial"]))
        self.tray_start.setEnabled(bool(st["serial"]))
        self.tray_stop.setEnabled(bool(st["serial"]))
        self.tray.setToolTip(
            f"{APP_NAME}\n{st['model'] or 'sin tablet'}\n"
            f"{st['video_fps']:.0f} fps · lapiz {st['pen_hz']:.0f} Hz")

    def _append_log(self, msg: str) -> None:
        stamp = __import__("time").strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"{stamp}  {msg}")

    # ------------------------------------------------------------------ ventana
    def _start_clicked(self) -> None:
        self.daemon.launch()
        if not self.daemon.serial:
            self.daemon.log("conecta la tablet por USB primero")

    def _show(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if self._quitting or not self.tray.isVisible():
            self._quit()
            return
        event.ignore()
        self.hide()
        if not self._tray_tip_shown:
            self._tray_tip_shown = True
            self.tray.showMessage(APP_NAME, "Sigue en segundo plano. Clic para abrir.",
                                  QSystemTrayIcon.Information, 2500)

    def _quit(self) -> None:
        self._quitting = True
        self.timer.stop()
        self.daemon.stop()
        self.tray.hide()
        QApplication.quit()


def run_gui(store: cfg.Store, daemon: Daemon, start_hidden: bool = False) -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName("penlink")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet("""
        QWidget { background:#0d1116; color:#e6edf3; font-size:13px; }
        QGroupBox { border:1px solid #2a3a66; border-radius:12px;
                    margin-top:10px; padding:12px 10px 8px 10px;
                    font-weight:600; color:#cfd8e3; }
        QGroupBox::title { subcontrol-origin: margin; left:12px; padding:0 4px; }
        QPushButton { background:#1b222a; border:1px solid #2a3540;
                      border-radius:9px; padding:8px 14px; color:#dbe6f0; }
        QPushButton:hover { background:#232d37; }
        QPushButton:disabled { color:#5b6570; border-color:#1d242b; }
        QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
            background:#151b21; border:1px solid #2a3540; border-radius:8px;
            padding:6px 8px; min-height:20px; }
        QTableWidget { background:#11161c; border:1px solid #232b34;
                       border-radius:10px; gridline-color:#1d242b; }
        QHeaderView::section { background:#151b21; border:none; padding:6px;
                               color:#8a96a3; }
        QTableWidget::item:selected { background:#1d3a4d; color:#eaf6ff; }
        QCheckBox { spacing:8px; }
        QScrollBar:vertical { background:#0d1116; width:10px; }
        QScrollBar::handle:vertical { background:#2a3540; border-radius:5px; }
        QMenu { background:#151b21; border:1px solid #2a3540; padding:6px; }
        QMenu::item { padding:6px 18px; border-radius:6px; }
        QMenu::item:selected { background:#2a3a66; }
        QPushButton:hover { border-color:#4b7dff; }
    """)
    window = MainWindow(store, daemon)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: window._quit())

    def show_request(*_):
        window._show_requested = True

    signal.signal(signal.SIGUSR1, show_request)
    window._show_requested = False
    if start_hidden:
        window.hide()
    else:
        window.show()
    return app.exec()
