from PySide2.QtCore import Qt
from PySide2.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QTableWidget,
    QTableWidgetItem, QPushButton, QDoubleSpinBox, QLabel, QTextEdit, QMessageBox,
    QHeaderView, QGroupBox, QFormLayout, QSpinBox, QDialog, QDialogButtonBox, QCheckBox, QGridLayout, QFileDialog)
import json
from pathlib import Path
from core.ah import absolute_humidity
from core.calibration import CalibrationProfile, validate_points, build_equalization_points


class CalibrationTab(QWidget):
    def __init__(self, get_client, logger, get_samples=None, parent=None):
        super().__init__(parent)
        self.get_client, self.logger = get_client, logger
        self.get_samples = get_samples or (lambda: {})
        self.profile = CalibrationProfile().load()
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(4)
        top = QHBoxLayout()
        self.channel = QComboBox()
        for i in range(8):
            self.channel.addItem(f'CH{i}', i)
        top.addWidget(QLabel('Канал')); top.addWidget(self.channel)
        self.import_btn = QPushButton('Импорт калибровки'); self.import_btn.clicked.connect(self.import_calibration); top.addWidget(self.import_btn)
        self.export_btn = QPushButton('Экспорт калибровки'); self.export_btn.clicked.connect(self.export_calibration); top.addWidget(self.export_btn)
        self.reset_all_btn = QPushButton('Сбросить всё'); self.reset_all_btn.clicked.connect(self.reset_all); top.addWidget(self.reset_all_btn)
        top.addStretch(1)
        root.addLayout(top)

        points_box = QGroupBox('Многоточечная калибровка (линейная интерполяция)')
        points_layout = QVBoxLayout(points_box)
        points_layout.setContentsMargins(7, 7, 7, 7)
        points_layout.setSpacing(3)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Raw T, °C', 'Ref T, °C', 'Raw H, %', 'Ref H, %'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setMaximumHeight(112)
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setAlternatingRowColors(True)
        points_layout.addWidget(self.table, 0)
        row = QHBoxLayout()
        for label, slot in [('Добавить точку', self.add_point), ('Текущие значения → Raw', self.fill_current),
                            ('Удалить строку', self.remove_point)]:
            b = QPushButton(label); b.clicked.connect(slot); row.addWidget(b)
        points_layout.addLayout(row)
        row2 = QHBoxLayout()
        for label, slot in [('Отправить точки T/H', self.send_points), ('Показать точки T', self.show_t),
                            ('Показать точки H', self.show_h)]:
            b = QPushButton(label); b.clicked.connect(slot); row2.addWidget(b)
        points_layout.addLayout(row2)
        clear = QHBoxLayout()
        bt = QPushButton('Сбросить T'); bt.clicked.connect(self.clear_t)
        bh = QPushButton('Сбросить H'); bh.clicked.connect(self.clear_h)
        clear.addWidget(bt); clear.addWidget(bh); clear.addStretch(1)
        points_layout.addLayout(clear)
        root.addWidget(points_box)

        equal_box = QGroupBox('Приравнивание каналов к эталонному')
        eq_layout = QVBoxLayout(equal_box)
        eq_layout.setContentsMargins(7, 7, 7, 7)
        eq_layout.setSpacing(3)
        eq_note = QLabel('1–5 снимков в разных режимах. Строится зависимость Raw → эталон. Перед приравниванием сбросьте прежние коррекции выбранных каналов.')
        eq_note.setWordWrap(True)
        eq_layout.addWidget(eq_note)
        eq_row = QHBoxLayout()
        self.equalize_btn = QPushButton('Приравнять каналы…'); self.equalize_btn.clicked.connect(self.open_equalize)
        eq_row.addWidget(self.equalize_btn); eq_row.addStretch(1); eq_layout.addLayout(eq_row)
        root.addWidget(equal_box)

        quick_box = QGroupBox('Быстрая одноточечная подстройка влажности по абсолютной влажности')
        form = QFormLayout(quick_box)
        form.setContentsMargins(7, 7, 7, 7)
        form.setVerticalSpacing(3)
        form.setHorizontalSpacing(8)
        self.rh_raw = self._spin(0, 100, 2)
        self.rh_ref = self._spin(0, 100, 2)
        form.addRow('Измеренная влажность rhRaw, %', self.rh_raw)
        form.addRow('Эталонная влажность rhRef, %', self.rh_ref)
        hcal2_buttons = QHBoxLayout()
        fill_rh = QPushButton('Подставить текущее RH в Raw'); fill_rh.clicked.connect(self.fill_hcal2_raw)
        apply = QPushButton('Применить поправку AH'); apply.clicked.connect(self.apply_hcal2)
        hcal2_buttons.addWidget(fill_rh); hcal2_buttons.addWidget(apply)
        form.addRow(hcal2_buttons)
        root.addWidget(quick_box)
        self.channel.currentIndexChanged.connect(self.load_channel)
        self.load_channel()

    @staticmethod
    def _spin(lo, hi, decimals=3):
        s = QDoubleSpinBox(); s.setRange(lo, hi); s.setDecimals(decimals); s.setSingleStep(0.1); s.setKeyboardTracking(False)
        return s

    def _client(self):
        client = self.get_client()
        if client is None or not hasattr(client, 'send_tcal'):
            raise RuntimeError('Сначала подключитесь к ESP32 по USB.')
        return client

    def load_channel(self):
        cfg = self.profile.channels[self.channel.currentData()]
        t, h = cfg.get('t', []), cfg.get('h', [])
        self.table.setRowCount(max(len(t), len(h)))
        for i in range(self.table.rowCount()):
            vals = [t[i][0] if i < len(t) else '', t[i][1] if i < len(t) else '',
                    h[i][0] if i < len(h) else '', h[i][1] if i < len(h) else '']
            for j, v in enumerate(vals):
                item = QTableWidgetItem(str(v)); item.setTextAlignment(Qt.AlignCenter); self.table.setItem(i, j, item)

    def add_point(self):
        if self.table.rowCount() < 5: self.table.insertRow(self.table.rowCount())
        else: QMessageBox.information(self, 'Лимит', 'Максимум 5 точек на величину.')

    def remove_point(self):
        row = self.table.currentRow()
        if row >= 0: self.table.removeRow(row)

    def collect(self):
        t, h = [], []
        for r in range(self.table.rowCount()):
            vals = [(self.table.item(r, c).text().strip() if self.table.item(r, c) else '') for c in range(4)]
            if vals[0] or vals[1]:
                if not vals[0] or not vals[1]: raise ValueError(f'Строка {r+1}: заполните Raw T и Ref T')
                t.append(tuple(map(float, vals[:2])))
            if vals[2] or vals[3]:
                if not vals[2] or not vals[3]: raise ValueError(f'Строка {r+1}: заполните Raw H и Ref H')
                h.append(tuple(map(float, vals[2:])))
        validate_points(t, -40, 85, 'Температура'); validate_points(h, 0, 100, 'Влажность')
        return t, h

    def send_points(self):
        try:
            t, h = self.collect(); client = self._client(); ch = self.channel.currentData()
            old = self.profile.channels[ch]
            # Clear each changed calibration before sending it, otherwise stale
            # higher-index points on the ESP32 could remain active.
            if t or t != old.get('t', []):
                client.clear_tcal(ch)
                for idx, (raw, ref) in enumerate(t): client.send_tcal(ch, idx, raw, ref)
            if h or h != old.get('h', []):
                client.clear_hcal(ch)
                for idx, (raw, ref) in enumerate(h): client.send_hcal_point(ch, idx, raw, ref)
                old['hcal2'] = None
            old['t'] = t; old['h'] = h
            self.profile.save()
            self.logger(f'CH{ch}: отправлено точек T={len(t)}, H={len(h)}')
        except Exception as e: QMessageBox.warning(self, 'Калибровка', str(e))

    def fill_current(self):
        ch = self.channel.currentData()
        samples = self.get_samples().get(ch, [])
        sample = samples[-1] if samples else None
        if not sample or not sample.ok:
            QMessageBox.information(self, 'Текущие значения', f'Для CH{ch} пока нет валидного измерения. Таблица не изменена.')
            return
        valid_t = sample.t is not None
        valid_h = sample.h is not None
        if not valid_t and not valid_h:
            QMessageBox.information(self, 'Текущие значения', f'Для CH{ch} нет действительных T/RH. Таблица не изменена.')
            return
        row = self.table.currentRow()
        if row < 0:
            row = self.table.rowCount()
            if row >= 5:
                QMessageBox.information(self, 'Лимит точек', 'Сначала удалите лишнюю строку: максимум пять точек.')
                return
            self.table.insertRow(row)
        if valid_t: self.table.setItem(row, 0, QTableWidgetItem(f'{sample.t:.3f}'))
        if valid_h: self.table.setItem(row, 2, QTableWidgetItem(f'{sample.h:.3f}'))
        changed = ', '.join(x for x, ok in [('T', valid_t), ('H', valid_h)] if ok)
        self.logger(f'CH{ch}: действительные {changed} подставлены в Raw строки {row + 1}; недействительные поля не изменены.')

    def open_equalize(self):
        dialog = EqualizeDialog(self.get_samples, self.channel.currentData(), self)
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            client = self._client()
            ref_ch = dialog.reference.currentData()
            targets = dialog.target_channels()
            snapshots = dialog.snapshots
            if not snapshots:
                raise ValueError('Сначала снимите хотя бы одну точку.')
            if not targets:
                raise ValueError('Выберите хотя бы один канал для приравнивания.')
            t_by_channel = build_equalization_points(snapshots, ref_ch, 't', targets)
            h_by_channel = build_equalization_points(snapshots, ref_ch, 'h', targets)
            usable = [ch for ch in targets if t_by_channel.get(ch) or h_by_channel.get(ch)]
            if not usable:
                raise ValueError('Для выбранных каналов нет действительных пар T/RH с эталоном.')
            details = []
            for ch in usable:
                tp, hp = t_by_channel.get(ch, []), h_by_channel.get(ch, [])
                if tp:
                    client.clear_tcal(ch)
                    for idx, (raw, ref) in enumerate(tp): client.send_tcal(ch, idx, raw, ref)
                    self.profile.channels[ch]['t'] = tp
                if hp:
                    client.clear_hcal(ch)
                    for idx, (raw, ref) in enumerate(hp): client.send_hcal_point(ch, idx, raw, ref)
                    self.profile.channels[ch]['h'] = hp
                    self.profile.channels[ch]['hcal2'] = None
                details.append(f'CH{ch}: T={len(tp)}, H={len(hp)}')
            self.profile.save()
            self.load_channel()
            self.logger(f'Приравнивание: эталон CH{ref_ch}; ' + '; '.join(details))
            skipped = sorted(set(targets) - set(usable))
            if skipped:
                self.logger('Без изменений (нет валидных пар): ' + ', '.join(f'CH{x}' for x in skipped), 'warning')
        except Exception as e:
            QMessageBox.warning(self, 'Приравнивание каналов', str(e))

    def fill_hcal2_raw(self):
        ch = self.channel.currentData()
        samples = self.get_samples().get(ch, [])
        sample = samples[-1] if samples else None
        if not sample or not sample.ok or sample.h is None:
            QMessageBox.information(self, 'Текущая влажность', f'Для CH{ch} нет действительного значения RH.')
            return
        self.rh_raw.setValue(float(sample.h))
        self.logger(f'CH{ch}: текущее RH={sample.h:.3f}% подставлено в Raw для hcal2')

    def apply_hcal2(self):
        try:
            ch = self.channel.currentData(); raw, ref = self.rh_raw.value(), self.rh_ref.value()
            samples = self.get_samples().get(ch, [])
            sample = samples[-1] if samples else None
            if not sample or not sample.ok or sample.t is None:
                raise RuntimeError(f'Для CH{ch} нет действительной температуры: сначала получите измерение.')
            offset = absolute_humidity(float(sample.t), ref) - absolute_humidity(float(sample.t), raw)
            self._client().send_hcal2(ch, raw, ref)
            self.profile.channels[ch]['hcal2'] = {'raw': float(raw), 'ref': float(ref)}
            self.profile.save()
            self.logger(f'CH{ch}: hcal2 отправлена (Raw RH={raw:.3f}%, Ref RH={ref:.3f}%); профиль сохранён')
        except Exception as e: QMessageBox.warning(self, 'hcal2', str(e))

    def export_calibration(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт калибровки', 'aht25_calibration.json', 'JSON (*.json)')
        if not path: return
        try:
            self.profile.save()
            data = {'format': 'AHT25 calibration', 'version': 1, 'channels': {str(ch): {
                't': cfg.get('t', []), 'h': cfg.get('h', []), 'hcal2': cfg.get('hcal2')
            } for ch, cfg in self.profile.channels.items()}}
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            self.logger(f'Калибровка экспортирована: {path}')
        except Exception as e: QMessageBox.warning(self, 'Экспорт калибровки', str(e))

    def import_calibration(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Импорт калибровки', '', 'JSON (*.json)')
        if not path: return
        try:
            data = json.loads(Path(path).read_text(encoding='utf-8'))
            channels = data.get('channels')
            if not isinstance(channels, dict): raise ValueError('В файле отсутствует объект channels.')
            new_profile = {ch: {'t': [], 'h': [], 'hcal2': None} for ch in range(8)}
            legacy_ah_channels = []
            for key, cfg in channels.items():
                ch = int(key)
                if ch not in range(8) or not isinstance(cfg, dict): raise ValueError(f'Некорректный канал: {key}')
                t = [tuple(map(float, p)) for p in cfg.get('t', [])]
                h = [tuple(map(float, p)) for p in cfg.get('h', [])]
                validate_points(t, -40, 85, f'CH{ch} температура')
                validate_points(h, 0, 100, f'CH{ch} влажность')
                hcal2 = cfg.get('hcal2')
                if hcal2 is None and abs(float(cfg.get('offset_ah', 0.0))) > 1e-9:
                    legacy_ah_channels.append(ch)
                if hcal2 is not None:
                    if not isinstance(hcal2, dict): raise ValueError(f'CH{ch}: некорректная hcal2')
                    raw, ref = float(hcal2['raw']), float(hcal2['ref'])
                    if not (0 <= raw <= 100 and 0 <= ref <= 100): raise ValueError(f'CH{ch}: Raw/Ref RH должны быть в диапазоне 0…100')
                    hcal2 = {'raw': raw, 'ref': ref}
                new_profile[ch] = {'t': t, 'h': h, 'hcal2': hcal2}
            client = self._client()
            # Сначала очищаем оба вида калибровки на каждом канале, затем загружаем профиль целиком.
            for ch in range(8):
                client.clear_tcal(ch); client.clear_hcal(ch)
                cfg = new_profile[ch]
                for idx, (raw, ref) in enumerate(cfg['t']): client.send_tcal(ch, idx, raw, ref)
                for idx, (raw, ref) in enumerate(cfg['h']): client.send_hcal_point(ch, idx, raw, ref)
                if cfg['hcal2'] is not None:
                    client.send_hcal2(ch, cfg['hcal2']['raw'], cfg['hcal2']['ref'])
            self.profile.channels = new_profile
            self.profile.save(); self.load_channel()
            self.logger(f'Калибровка импортирована и отправлена на ESP32: {path}')
            message = 'Профиль загружен и отправлен на все 8 каналов. Поправки абсолютной влажности повторно рассчитаны ESP32 по сохранённым Raw/Ref и текущей температуре.'
            if legacy_ah_channels:
                message += '\n\nВ старом файле найдены только offset AH без исходных Raw/Ref для каналов: ' + ', '.join(map(str, legacy_ah_channels)) + '. Эти поправки нельзя восстановить старой командой /hcal2; остальные калибровки импортированы.'
            QMessageBox.information(self, 'Импорт калибровки', message)
        except Exception as e: QMessageBox.warning(self, 'Импорт калибровки', str(e))

    def reset_all(self):
        if QMessageBox.question(self, 'Сброс всех калибровок',
            'Очистить калибровки температуры и влажности на всех 8 каналах ESP32 и в локальном профиле?') != QMessageBox.Yes:
            return
        try:
            client = self._client()
            for ch in range(8):
                client.clear_tcal(ch); client.clear_hcal(ch)
            self.profile.channels = {i: {'t': [], 'h': [], 'hcal2': None} for i in range(8)}
            self.profile.save(); self.load_channel()
            self.rh_raw.setValue(0); self.rh_ref.setValue(0)
            self.logger('Все калибровки T/RH сброшены на CH0–CH7.')
            QMessageBox.information(self, 'Сброс', 'Калибровки температуры и влажности сброшены на всех каналах.')
        except Exception as e: QMessageBox.warning(self, 'Сброс всех калибровок', str(e))

    def show_t(self):
        try: self._client().show_tcal(self.channel.currentData())
        except Exception as e: QMessageBox.warning(self, 'Просмотр T', str(e))

    def show_h(self):
        try: self._client().show_hcal(self.channel.currentData())
        except Exception as e: QMessageBox.warning(self, 'Просмотр H', str(e))

    def clear_t(self): self._clear('t')
    def clear_h(self): self._clear('h')

    def _clear(self, kind):
        ch = self.channel.currentData()
        try:
            client = self._client()
            (client.clear_tcal if kind == 't' else client.clear_hcal)(ch)
            self.profile.channels[ch][kind] = []
            if kind == 'h': self.profile.channels[ch]['hcal2'] = None
            self.profile.save(); self.load_channel()
            self.logger(f'CH{ch}: сброс калибровки {kind.upper()} отправлен')
        except Exception as e: QMessageBox.warning(self, 'Сброс калибровки', str(e))

    def append_device_response(self, line):
        self.logger(f'← {line}')


class EqualizeDialog(QDialog):
    def __init__(self, get_samples, initial_reference=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Приравнивание каналов')
        self.resize(1050, 620)
        self.setMinimumSize(760, 500)
        self.get_samples = get_samples
        self.snapshots = []
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(4)
        top = QHBoxLayout()
        self.reference = QComboBox()
        for ch in range(8): self.reference.addItem(f'CH{ch} — эталон', ch)
        self.reference.setCurrentIndex(max(0, min(7, int(initial_reference))))
        top.addWidget(QLabel('Эталонный канал:')); top.addWidget(self.reference)
        top.addStretch(1)
        add = QPushButton('Снять точку с текущих показаний'); add.clicked.connect(self.capture)
        remove = QPushButton('Удалить выбранную точку'); remove.clicked.connect(self.remove_selected)
        top.addWidget(add); top.addWidget(remove)
        root.addLayout(top)

        targets_box = QGroupBox('Каналы, которые нужно приравнять')
        targets_layout = QGridLayout(targets_box)
        self.targets = {}
        for ch in range(8):
            cb = QCheckBox(f'CH{ch}')
            cb.setChecked(ch != int(initial_reference))
            self.targets[ch] = cb
            targets_layout.addWidget(cb, ch // 4, ch % 4)
        self.reference.currentIndexChanged.connect(self._reference_changed)
        root.addWidget(targets_box)

        self.table = QTableWidget(0, 17)
        self.table.setHorizontalHeaderLabels(['№'] + [f'T CH{i}, °C' for i in range(8)] + [f'H CH{i}, %' for i in range(8)])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.setAlternatingRowColors(True)
        root.addWidget(self.table, 1)
        note = QLabel('Снимайте до 5 точек в разных режимах. Для каждой точки обязательны действительные показания эталона; выбранные каналы без действительных данных пропускаются. При записи обновятся только выбранные каналы и только те величины (T/RH), для которых есть валидные пары. Остальные калибровки останутся без изменений.')
        note.setWordWrap(True)
        root.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('Построить и записать калибровки')
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._reference_changed()

    def _reference_changed(self):
        ref = self.reference.currentData()
        for ch, cb in self.targets.items():
            if ch == ref:
                cb.setChecked(False)
                cb.setEnabled(False)
            else:
                cb.setEnabled(True)

    def target_channels(self):
        return [ch for ch, cb in self.targets.items() if cb.isChecked() and ch != self.reference.currentData()]

    def capture(self):
        if len(self.snapshots) >= 5:
            QMessageBox.information(self, 'Лимит точек', 'Поддерживается не более пяти точек.')
            return
        selected = self.target_channels()
        if not selected:
            QMessageBox.information(self, 'Каналы', 'Выберите хотя бы один канал для приравнивания.')
            return
        ref_ch = self.reference.currentData()
        history = self.get_samples()
        def valid_sample(ch):
            q = history.get(ch, [])
            sample = q[-1] if q else None
            if not sample or not sample.ok:
                return None
            t = float(sample.t) if sample.t is not None else None
            h = float(sample.h) if sample.h is not None else None
            return {'t': t, 'h': h} if t is not None or h is not None else None
        ref_sample = valid_sample(ref_ch)
        if ref_sample is None:
            QMessageBox.warning(self, 'Нет эталонных данных', f'Для эталонного CH{ref_ch} нет действительных показаний. Снимок не добавлен.')
            return
        snap = {'t': {}, 'h': {}}
        for kind in ('t', 'h'):
            ref_value = ref_sample[kind]
            if ref_value is None:
                continue
            snap[kind][ref_ch] = ref_value
            for ch in selected:
                sample = valid_sample(ch)
                if sample is not None and sample[kind] is not None:
                    snap[kind][ch] = sample[kind]
        if not any(len(snap[kind]) > 1 for kind in ('t', 'h')):
            QMessageBox.warning(self, 'Нет действительных данных', 'Ни у одного выбранного канала нет действительной пары с эталоном. Снимок не добавлен.')
            return
        self.snapshots.append(snap)
        row = self.table.rowCount(); self.table.insertRow(row)
        vals = [str(row + 1)]
        for kind in ('t', 'h'):
            vals.extend([f'{snap[kind][ch]:.3f}' if ch in snap[kind] else '—' for ch in range(8)])
        for col, value in enumerate(vals):
            item = QTableWidgetItem(value); item.setTextAlignment(Qt.AlignCenter); self.table.setItem(row, col, item)

    def remove_selected(self):
        row = self.table.currentRow()
        if row < 0: return
        self.table.removeRow(row); self.snapshots.pop(row)
        for r in range(self.table.rowCount()): self.table.item(r, 0).setText(str(r + 1))

    def accept(self):
        if not self.snapshots:
            QMessageBox.warning(self, 'Нет точек', 'Снимите хотя бы одну точку.')
            return
        if not self.target_channels():
            QMessageBox.warning(self, 'Каналы', 'Выберите хотя бы один канал для приравнивания.')
            return
        super().accept()

