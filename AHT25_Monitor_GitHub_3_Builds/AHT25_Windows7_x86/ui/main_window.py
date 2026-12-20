import logging
import time
from logging.handlers import RotatingFileHandler
from collections import deque
from datetime import datetime
from pathlib import Path

import pyqtgraph as pg
from PyQt5.QtCore import QSettings, QTimer, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction
from PyQt5.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget,
    QTableWidget, QTableWidgetItem, QPushButton, QComboBox, QLabel, QMessageBox, QTextEdit,
    QStatusBar, QFileDialog, QCheckBox, QSpinBox, QDoubleSpinBox, QSplitter, QGroupBox,
    QHeaderView, QAbstractItemView, QFormLayout, QLineEdit, QScrollArea)

from device_io.serial_client import SerialClient, available_ports
from device_io.wifi_client import WiFiClient
from core.csv_writer import SampleCSVWriter
from ui.calib_tab import CalibrationTab


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('AHT25 Monitor — USB / Wi-Fi')
        self.resize(1280, 820)
        self.setMinimumSize(900, 620)
        self.settings = QSettings('AHT25Tools', 'AHT25Monitor')
        self.client = None
        self.client_kind = None
        self.writer = None
        self.history = {i: deque(maxlen=20000) for i in range(8)}
        self.last_seen = {i: 0.0 for i in range(8)}
        self.rx_count = 0
        self.err_count = 0
        self.device_mode = 'OFF'
        self.packet_rate = 0.0
        self.last_packet_time = 0.0
        self._block_samples = []
        self._block_target = 1
        self._request_remaining = 0
        self._request_channels = list(range(8))
        self.logger = logging.getLogger('aht25')
        self.logger.setLevel(logging.INFO)
        if not self.logger.handlers:
            handler = RotatingFileHandler('app.log', maxBytes=1_000_000, backupCount=3, encoding='utf-8')
            handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
            self.logger.addHandler(handler)

        self.tabs = QTabWidget(); self.setCentralWidget(self.tabs)
        self._build_monitor()
        self._build_service_tab()
        self.setStatusBar(QStatusBar())
        self._apply_soft_theme()

        self.refresh_timer = QTimer(self); self.refresh_timer.timeout.connect(self.refresh_table); self.refresh_timer.start(300)
        self.plot_timer = QTimer(self); self.plot_timer.timeout.connect(self.refresh_plot); self.plot_timer.start(350)
        self.block_timer = QTimer(self); self.block_timer.setSingleShot(True); self.block_timer.timeout.connect(self.start_request_block)
        self.send_timer = QTimer(self); self.send_timer.setSingleShot(True); self.send_timer.timeout.connect(self.send_next_request)
        self._shortcuts(); self.refresh_ports(); self.update_status()
        self.log('Приложение запущено. Выберите USB или Wi-Fi и подключитесь к ESP32.')

    def _build_monitor(self):
        w = QWidget(); root = QVBoxLayout(w); root.setContentsMargins(8, 8, 8, 8)
        conn = QHBoxLayout()
        self.transport = QComboBox(); self.transport.addItems(['USB', 'Wi-Fi']); self.transport.setCurrentText(self.settings.value('transport', 'USB')); conn.addWidget(QLabel('Подключение')); conn.addWidget(self.transport)
        self.ip_edit = QLineEdit(self.settings.value('device_ip', '')); self.ip_edit.setPlaceholderText('IP ESP32'); self.ip_edit.setMaximumWidth(150); conn.addWidget(self.ip_edit)
        self.port_label = QLabel('COM-порт'); conn.addWidget(self.port_label)
        self.port = QComboBox(); self.port.setMinimumWidth(130); conn.addWidget(self.port)
        self.refresh_ports_btn = QPushButton('Обновить'); self.refresh_ports_btn.clicked.connect(self.refresh_ports); conn.addWidget(self.refresh_ports_btn)
        self.connect_btn = QPushButton('Подключиться'); self.connect_btn.clicked.connect(self.toggle_connection); conn.addWidget(self.connect_btn)
        self.baud_label = QLabel('Скорость'); conn.addWidget(self.baud_label)
        self.baud = QComboBox(); self.baud.addItems(['115200', '230400', '57600', '9600']); self.baud.setCurrentText('115200'); conn.addWidget(self.baud)
        self.transport.currentTextChanged.connect(self._transport_changed)
        self._transport_changed(self.transport.currentText())
        self.record_btn = QPushButton('Начать запись CSV'); self.record_btn.clicked.connect(self.toggle_recording); conn.addWidget(self.record_btn)
        conn.addStretch(1)
        root.addLayout(conn)


        splitter = QSplitter(Qt.Horizontal)
        graph_panel = QWidget(); graph_layout = QVBoxLayout(graph_panel); graph_layout.setContentsMargins(0, 0, 6, 0)
        select_row = QHBoxLayout(); select_row.addWidget(QLabel('Каналы на графиках:'))
        self.channel_select = QComboBox(); self.channel_select.addItem('Все каналы', 'all')
        for i in range(8): self.channel_select.addItem(f'CH{i}', i)
        select_row.addWidget(self.channel_select)
        self.graph_window = QSpinBox(); self.graph_window.setRange(10, 3600); self.graph_window.setValue(int(self.settings.value('graph_window', 300)))
        select_row.addWidget(QLabel('Окно, с')); select_row.addWidget(self.graph_window); select_row.addStretch(1)
        graph_layout.addLayout(select_row)
        self.temp_plot = pg.PlotWidget(); self.temp_plot.setBackground('#E3E6EA'); self.temp_plot.showGrid(x=True, y=True, alpha=.32)
        self.temp_plot.addLegend(); self.temp_plot.setLabel('left', 'Температура, °C'); self.temp_plot.setLabel('bottom', 'Время относительно сейчас, с')
        self.hum_plot = pg.PlotWidget(); self.hum_plot.setBackground('#E3E6EA'); self.hum_plot.showGrid(x=True, y=True, alpha=.32)
        self.hum_plot.addLegend(); self.hum_plot.setLabel('left', 'Относительная влажность, %'); self.hum_plot.setLabel('bottom', 'Время относительно сейчас, с')
        # High-contrast palette: avoid pale cyan/yellow on the light-gray plot background.
        plot_colors = ['#0057B8', '#D62728', '#16803C', '#7B2CBF',
                       '#D05A00', '#263238', '#C2185B', '#5B6E00']
        for plot in (self.temp_plot, self.hum_plot):
            for axis_name in ('left', 'bottom'):
                axis = plot.getPlotItem().getAxis(axis_name)
                axis.setPen('#59636E'); axis.setTextPen('#263238')
        self.temp_curves = []; self.hum_curves = []
        for i, color in enumerate(plot_colors):
            pen = pg.mkPen(color=color, width=2)
            self.temp_curves.append(self.temp_plot.plot(pen=pen, name=f'T CH{i}'))
            self.hum_curves.append(self.hum_plot.plot(pen=pen, name=f'H CH{i}'))
        graph_layout.addWidget(self.temp_plot, 1); graph_layout.addWidget(self.hum_plot, 1)

        table_panel = QWidget(); table_layout = QVBoxLayout(table_panel); table_layout.setContentsMargins(6, 0, 0, 0)
        table_layout.addWidget(QLabel('Текущие показания — все 8 каналов'))
        self.table = QTableWidget(8, 6)
        self.table.setHorizontalHeaderLabels(['Канал', 'T, °C', 'RH, %', 'AH, г/м³', 'Статус', 'Время'])
        self.table.verticalHeader().setVisible(False); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setMinimumWidth(440)
        table_layout.addWidget(self.table, 1)
        self.last_packet_label = QLabel('Ожидание данных…'); self.last_packet_label.setWordWrap(True); table_layout.addWidget(self.last_packet_label)
        splitter.addWidget(graph_panel); splitter.addWidget(table_panel)
        splitter.setStretchFactor(0, 3); splitter.setStretchFactor(1, 2); splitter.setSizes([850, 520])
        root.addWidget(splitter, 1)
        self.channel_select.currentIndexChanged.connect(self.refresh_plot)
        self.tabs.addTab(w, 'Мониторинг')

    def _build_service_tab(self):
        service = QWidget()
        outer = QHBoxLayout(service)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)
        splitter = QSplitter(Qt.Horizontal)

        left = QWidget(); left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(5)
        logic_box = QGroupBox('Настройки логики измерений')
        logic = QVBoxLayout(logic_box)
        logic.setContentsMargins(8, 8, 8, 8)
        logic.setSpacing(5)
        poll_row = QHBoxLayout()
        self.poll_enabled = QCheckBox('Автоматический опрос (USB DEMAND / Wi-Fi HTTP)')
        self.poll_enabled.toggled.connect(self.toggle_polling)
        poll_row.addWidget(self.poll_enabled)
        self.demand_once = QPushButton('Запросить блок сейчас')
        self.demand_once.clicked.connect(self.request_block_now)
        poll_row.addWidget(self.demand_once)
        logic.addLayout(poll_row)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setHorizontalSpacing(8); form.setVerticalSpacing(4)
        self.block_interval = QDoubleSpinBox(); self.block_interval.setRange(0.1, 3600); self.block_interval.setDecimals(2)
        self.block_interval.setSingleStep(0.1); self.block_interval.setValue(float(self.settings.value('block_interval', 1.0)))
        self.measure_count = QSpinBox(); self.measure_count.setRange(1, 100); self.measure_count.setValue(int(self.settings.value('measure_count', 1)))
        self.aggregation = QComboBox(); self.aggregation.addItem('Среднее арифметическое', 'mean'); self.aggregation.addItem('Медиана', 'median')
        self.aggregation.setCurrentIndex(0 if self.settings.value('aggregation', 'mean') == 'mean' else 1)
        self.timeout = QDoubleSpinBox(); self.timeout.setRange(0.1, 5.0); self.timeout.setSingleStep(0.05); self.timeout.setDecimals(2)
        self.timeout.setValue(float(self.settings.value('timeout', 0.25)))
        self.data_folder = QLineEdit(self.settings.value('data_folder', 'data'))
        folder_row = QHBoxLayout(); folder_row.addWidget(self.data_folder, 1)
        browse = QPushButton('…'); browse.setMaximumWidth(38); browse.clicked.connect(self.choose_data_folder); folder_row.addWidget(browse)
        form.addRow('Интервал между блоками, с', self.block_interval)
        form.addRow('Измерений в блоке (1–100)', self.measure_count)
        form.addRow('Агрегация T и RH', self.aggregation)
        form.addRow('Таймаут чтения USB, с', self.timeout)
        form.addRow('Папка CSV', folder_row)
        for label in (self.block_interval, self.measure_count, self.aggregation, self.timeout):
            label.setMinimumWidth(110)
        logic.addLayout(form)
        save_logic = QPushButton('Сохранить настройки сервиса')
        save_logic.clicked.connect(self.open_settings)
        logic.addWidget(save_logic)
        left_layout.addWidget(logic_box)

        self.calib = CalibrationTab(lambda: self.client, self.log, get_samples=lambda: self.history)
        calib_box = QGroupBox('Калибровка датчиков')
        cb_layout = QVBoxLayout(calib_box)
        cb_layout.setContentsMargins(7, 7, 7, 7)
        cb_layout.setSpacing(2)
        cb_layout.addWidget(self.calib)
        left_layout.addWidget(calib_box, 1)

        right = QWidget(); right_layout = QVBoxLayout(right); right_layout.setContentsMargins(3, 0, 0, 0)
        log_title = QLabel('Журнал / ESP32')
        log_title.setWordWrap(True)
        right_layout.addWidget(log_title)
        self.log_view = QTextEdit(); self.log_view.setReadOnly(True); right_layout.addWidget(self.log_view, 1)
        clear = QPushButton('Очистить журнал'); clear.clicked.connect(self.log_view.clear); right_layout.addWidget(clear)
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_scroll.setFrameShape(QScrollArea.NoFrame)
        left_scroll.setWidget(left)
        splitter.addWidget(left_scroll); splitter.addWidget(right)
        splitter.setStretchFactor(0, 5); splitter.setStretchFactor(1, 1); splitter.setChildrenCollapsible(False); splitter.setSizes([1050, 250])
        splitter.setHandleWidth(5)
        right.setMinimumWidth(190); right.setMaximumWidth(330)
        outer.addWidget(splitter)
        self.tabs.addTab(service, 'Сервис')

    def _apply_soft_theme(self):
        self.setStyleSheet("""
            QWidget { background: #f3f6f5; color: #293638; font-size: 10pt; }
            QMainWindow, QTabWidget::pane { background: #f3f6f5; }
            QTabBar::tab { background: #e4ece9; color: #405653; padding: 9px 18px; margin-right: 3px;
                           border: 1px solid #d5e0dc; border-bottom: none; border-top-left-radius: 7px; border-top-right-radius: 7px; }
            QTabBar::tab:selected { background: #ffffff; color: #263d39; font-weight: 600; }
            QGroupBox { background: #ffffff; border: 1px solid #d8e2de; border-radius: 8px; margin-top: 12px; padding: 10px; font-weight: 600; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #58716b; }
            QPushButton { background: #dce9e4; color: #29443d; border: 1px solid #c5d8d0; border-radius: 6px; padding: 7px 12px; }
            QPushButton:hover { background: #cfe0d9; }
            QPushButton:pressed { background: #bfd4cb; }
            QPushButton:disabled { color: #9aa8a3; background: #edf1ef; }
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTableWidget, QTextEdit {
                background: #ffffff; border: 1px solid #d3ded9; border-radius: 5px; padding: 4px; selection-background-color: #b9d4c9;
            }
            QHeaderView::section { background: #e7efec; color: #405650; border: none; border-bottom: 1px solid #d2dfd9; padding: 7px; }
            QStatusBar { background: #e8efec; color: #4a6059; }
            QSplitter::handle { background: #dce6e1; width: 3px; }
        """)

    def choose_data_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Папка для CSV', self.data_folder.text() or '.')
        if folder: self.data_folder.setText(folder)

    def _shortcuts(self):
        for seq, fn in [('Ctrl+O', self.toggle_connection), ('Ctrl+S', self.toggle_recording), ('Ctrl+L', self.clear_graphs)]:
            action = QAction(self); action.setShortcut(QKeySequence(seq)); action.triggered.connect(fn); self.addAction(action)

    def log(self, msg, level='info'):
        getattr(self.logger, level if level in ('info', 'warning', 'error') else 'info')(msg)
        if hasattr(self, 'log_view'): self.log_view.append(f"{datetime.now().strftime('%H:%M:%S')}  {msg}")

    def refresh_ports(self):
        current = self.port.currentText(); self.port.clear(); self.port.addItems(available_ports())
        idx = self.port.findText(current)
        if idx >= 0: self.port.setCurrentIndex(idx)
        if self.port.count() == 0: self.log('COM-порты не обнаружены. Проверьте USB-кабель и драйвер USB-UART.', 'warning')

    def _transport_changed(self, mode):
        wifi = mode == 'Wi-Fi'
        self.ip_edit.setVisible(wifi)
        self.port_label.setVisible(not wifi); self.port.setVisible(not wifi)
        self.refresh_ports_btn.setVisible(not wifi); self.baud_label.setVisible(not wifi); self.baud.setVisible(not wifi)

    def toggle_connection(self):
        if self.client:
            self.disconnect_device(); return
        try:
            if self.transport.currentText() == 'Wi-Fi':
                ip = self.ip_edit.text().strip()
                if not ip:
                    QMessageBox.warning(self, 'Wi-Fi', 'Введите IP-адрес ESP32 (он отображается в правом верхнем углу дисплея).')
                    return
                self.settings.setValue('device_ip', ip)
                self.client = WiFiClient(ip, timeout=max(1.0, self.timeout.value()))
                self.client_kind = 'Wi-Fi'
            else:
                port = self.port.currentText()
                if not port:
                    QMessageBox.warning(self, 'USB', 'COM-порт не выбран. Нажмите «Обновить» после подключения платы.')
                    return
                self.client = SerialClient(port, timeout=self.timeout.value(), baud=int(self.baud.currentText()))
                self.client_kind = 'USB'
            worker = self.client.worker
            worker.samples.connect(self.on_samples); worker.error.connect(self.on_error)
            worker.message.connect(self.log); worker.mode.connect(self.on_mode)
            if hasattr(worker, 'response'): worker.response.connect(self.on_response)
            self.client.start()
            self.connect_btn.setText('Отключиться')
            if self.client_kind == 'Wi-Fi':
                self.calib.setEnabled(False)
                self.log(f'Выбран Wi-Fi: {ip}. Автоматический опрос включён; калибровочные команды доступны через USB.')
                self.poll_enabled.setChecked(True)
            else:
                self.calib.setEnabled(True)
                self.log(f'Открытие {port} на {self.baud.currentText()} бод')
        except Exception as exc:
            self.client = None; self.client_kind = None
            QMessageBox.warning(self, 'Подключение', str(exc))

    def disconnect_device(self):
        self.block_timer.stop(); self.send_timer.stop(); self.poll_enabled.blockSignals(True); self.poll_enabled.setChecked(False); self.poll_enabled.blockSignals(False)
        kind = self.client_kind or 'устройство'
        try: self.client.stop()
        except Exception as exc: self.log(f'Ошибка остановки {kind}: {exc}', 'error')
        self.client = None; self.client_kind = None; self.connect_btn.setText('Подключиться')
        self.calib.setEnabled(True)
        self.device_mode = 'OFF'; self.update_status(); self.log(f'{kind} отключено')

    def toggle_polling(self, enabled):
        if enabled and not self.client:
            self.poll_enabled.blockSignals(True); self.poll_enabled.setChecked(False); self.poll_enabled.blockSignals(False)
            QMessageBox.information(self, 'DEMAND', 'Сначала подключитесь к ESP32.')
            return
        if enabled:
            self.log('Автоматический DEMAND-опрос запущен'); self._automatic_block = True; self.start_request_block()
        else:
            self.block_timer.stop(); self.send_timer.stop(); self.log('Автоматический DEMAND-опрос остановлен')

    def request_block_now(self):
        if not self.client:
            QMessageBox.information(self, 'Подключение', 'Сначала подключитесь к ESP32.'); return
        self._automatic_block = False
        self.start_request_block()

    def start_request_block(self):
        if not self.client: return
        self._block_target = self.measure_count.value()
        self._request_remaining = self._block_target
        self._request_channels = list(range(8))
        self._block_samples = []
        self.send_next_request()

    def send_next_request(self):
        if not self.client or self._request_remaining <= 0: return
        try:
            self.client.get_values(self._request_channels)
            self._request_remaining -= 1
            if self._request_remaining > 0:
                self.send_timer.start(80)
        except Exception as exc:
            self.on_error(f'Не удалось отправить /get_value: {exc}')

    def on_samples(self, samples):
        self.rx_count += 1
        self._block_samples.append(samples)
        if len(self._block_samples) < self._block_target:
            self.last_packet_label.setText(f'Получено {len(self._block_samples)} из {self._block_target} измерений текущего блока')
            return
        completed_count = self._block_target
        batch = self._aggregate_block(self._block_samples)
        self._block_samples = []
        self._block_target = 1
        now = time.monotonic()
        if self.last_packet_time:
            dt = now - self.last_packet_time
            if dt > 0: self.packet_rate = .8 * self.packet_rate + .2 * (1.0 / dt)
        self.last_packet_time = now
        for sample in batch:
            self.history[sample.ch].append(sample); self.last_seen[sample.ch] = now
        if self.writer:
            try: self.writer.write(batch, self.client_kind or 'unknown')
            except Exception as exc: self.on_error(f'CSV: {exc}')
        self.last_packet_label.setText(f'Последний блок: {completed_count} измерений; принято пакетов: {self.rx_count}')
        self.update_status()
        if self.poll_enabled.isChecked():
            self.block_timer.start(max(100, int(self.block_interval.value() * 1000)))

    def _aggregate_block(self, frames):
        import statistics
        result = []
        method = self.aggregation.currentData()
        for ch in range(8):
            good = [f[ch] for f in frames if ch < len(f) and f[ch].ok and f[ch].t is not None and f[ch].h is not None]
            if not good:
                from core.models import ChannelSample
                result.append(ChannelSample.create(ch, None, None, ok=False)); continue
            fn = statistics.mean if method == 'mean' else statistics.median
            t = float(fn([s.t for s in good])); h = float(fn([s.h for s in good]))
            result.append(__import__('core.models', fromlist=['ChannelSample']).ChannelSample.create(ch, t, h, raw_t=t, raw_h=h))
        return result

    def on_error(self, msg):
        self.err_count += 1; self.log(msg, 'error'); self.update_status()

    def on_mode(self, mode): self.device_mode = mode; self.update_status()

    def on_response(self, msg):
        self.log(f'Ответ устройства: {msg}')

    def refresh_table(self):
        interval = max(.1, self.block_interval.value())
        for ch in range(8):
            samples = self.history[ch]; sample = samples[-1] if samples else None
            stale = not sample or time.monotonic() - self.last_seen[ch] > max(3 * interval, 5)
            vals = [f'CH{ch}', f'{sample.t:.2f}' if sample and sample.t is not None else '—',
                    f'{sample.h:.2f}' if sample and sample.h is not None else '—',
                    f'{sample.ah:.3f}' if sample and sample.ah is not None else '—',
                    'OK' if sample and sample.ok and not stale else 'Нет данных',
                    sample.ts.astimezone().strftime('%H:%M:%S') if sample else '—']
            for col, val in enumerate(vals):
                item = QTableWidgetItem(val); item.setTextAlignment(Qt.AlignCenter)
                if stale or (sample and not sample.ok): item.setBackground(__import__('PyQt5.QtGui', fromlist=['QColor']).QColor('#f4e9e5'))
                self.table.setItem(ch, col, item)

    def refresh_plot(self, *_):
        selected = self.channel_select.currentData()
        if selected == 'all': visible = set(range(8))
        else: visible = {int(selected)}
        now = time.time(); window = self.graph_window.value()
        for ch in range(8):
            show = ch in visible
            self.temp_curves[ch].setVisible(show); self.hum_curves[ch].setVisible(show)
            data = [s for s in self.history[ch] if s.ts.timestamp() >= now - window and s.ok]
            self.temp_curves[ch].setData([s.ts.timestamp() - now for s in data], [s.t for s in data if s.t is not None])
            self.hum_curves[ch].setData([s.ts.timestamp() - now for s in data], [s.h for s in data if s.h is not None])
        self.temp_plot.setXRange(-window, 0, padding=0); self.hum_plot.setXRange(-window, 0, padding=0)

    def clear_graphs(self):
        for queue in self.history.values(): queue.clear()
        self.log('История графиков очищена')

    def toggle_recording(self):
        if self.writer:
            self.writer.close(); self.writer = None; self.record_btn.setText('Начать запись CSV'); self.log('Запись CSV остановлена'); return
        folder = Path(self.data_folder.text().strip() or 'data'); folder.mkdir(parents=True, exist_ok=True)
        default = folder / f"aht25_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path, _ = QFileDialog.getSaveFileName(self, 'Файл CSV', str(default), 'CSV (*.csv)')
        if not path: return
        try:
            self.writer = SampleCSVWriter(path).open(append=True)
            self.record_btn.setText('Остановить запись'); self.log(f'Запись CSV: {path}')
        except Exception as exc:
            self.writer = None; QMessageBox.critical(self, 'CSV', str(exc))

    def open_settings(self):
        self.settings.setValue('block_interval', self.block_interval.value())
        self.settings.setValue('measure_count', self.measure_count.value())
        self.settings.setValue('aggregation', self.aggregation.currentData())
        self.settings.setValue('timeout', self.timeout.value())
        self.settings.setValue('data_folder', self.data_folder.text())
        self.log('Настройки сервиса сохранены')

    def update_status(self):
        self.statusBar().showMessage(f'Режим: {self.device_mode} | Транспорт: {self.client_kind or "—"} | Пакетов: {self.rx_count} | Ошибок: {self.err_count} | Частота: {self.packet_rate:.2f} Гц')

    def closeEvent(self, event):
        self.block_timer.stop(); self.send_timer.stop()
        if self.client: self.disconnect_device()
        if self.writer: self.writer.close(); self.writer = None
        self.settings.setValue('block_interval', self.block_interval.value())
        self.settings.setValue('measure_count', self.measure_count.value())
        self.settings.setValue('aggregation', self.aggregation.currentData())
        self.settings.setValue('device_ip', self.ip_edit.text() if hasattr(self, 'ip_edit') else '')
        self.settings.setValue('transport', self.transport.currentText() if hasattr(self, 'transport') else 'USB')
        self.settings.setValue('graph_window', self.graph_window.value())
        if hasattr(self, 'timeout'): self.settings.setValue('timeout', self.timeout.value())
        if hasattr(self, 'data_folder'): self.settings.setValue('data_folder', self.data_folder.text())
        event.accept()
