import re
import threading
import time
from collections import deque

import serial
from serial.tools import list_ports
from PySide6.QtCore import QThread, Signal

from core.models import ChannelSample
from device_io.device_client import DeviceClient


def available_ports():
    return [p.device for p in list_ports.comports()]


def _number(token):
    token = token.strip().replace(';', '')
    if token in ('--', 'nan', 'NaN', 'NAN', ''):
        return None
    return float(token.replace(',', '.'))


def parse_sample_line(line):
    """Parse either 16-field ON frame or a compact response for requested channels."""
    line = line.strip().lstrip('\ufeff')
    # Accept optional prefixes used by simple ESP32 sketches.
    for prefix in ('DATA:', 'VALUES:', 'GET_VALUE:', 'OK:'):
        if line.upper().startswith(prefix):
            line = line[len(prefix):].strip()
    parts = [x.strip() for x in re.split(r'[,;\t]+', line) if x.strip()]
    if len(parts) == 16:
        channels = list(range(8))
    elif len(parts) % 2 == 0 and 2 <= len(parts) <= 16:
        channels = None
    else:
        raise ValueError(f"Ожидалось 16 полей или пары T,H; получено {len(parts)}: {line[:100]}")
    values = [_number(x) for x in parts]
    result = []
    if channels is None:
        raise ValueError('Для короткого ответа требуется список ожидаемых каналов')
    for i, ch in enumerate(channels):
        t, h = values[2*i:2*i+2]
        ok = t is not None and h is not None and -80 <= t <= 120 and 0 <= h <= 100
        result.append(ChannelSample.create(ch, t if ok else None, h if ok else None,
                                           raw_t=t, raw_h=h, ok=ok))
    return result


def parse_compact_line(line, channels):
    line = line.strip().lstrip('\ufeff')
    for prefix in ('DATA:', 'VALUES:', 'GET_VALUE:', 'OK:'):
        if line.upper().startswith(prefix):
            line = line[len(prefix):].strip()
    parts = [x.strip() for x in re.split(r'[,;\t]+', line) if x.strip()]
    if len(parts) == 16:
        return parse_sample_line(line)
    if len(parts) != 2 * len(channels):
        raise ValueError(f"Ответ: ожидалось {2*len(channels)} полей, получено {len(parts)}")
    vals = [_number(x) for x in parts]
    result = []
    for i, ch in enumerate(channels):
        t, h = vals[2*i:2*i+2]
        ok = t is not None and h is not None and -80 <= t <= 120 and 0 <= h <= 100
        result.append(ChannelSample.create(ch, t if ok else None, h if ok else None,
                                           raw_t=t, raw_h=h, ok=ok))
    return result


def parse_csv_line(line):
    samples = parse_sample_line(line)
    return samples

def parse_demand_line(line, channels):
    return parse_compact_line(line, channels)


class SerialWorker(QThread):
    samples = Signal(list)
    message = Signal(str)
    error = Signal(str)
    mode = Signal(str)
    response = Signal(str)

    def __init__(self, port, baud=115200, timeout=0.25, parent=None):
        super().__init__(parent)
        self.port, self.baud, self.timeout = port, baud, timeout
        self._running = True
        self.ser = None
        self._pending = deque()
        self._lock = threading.Lock()
        self._last_data = 0.0

    def run(self):
        try:
            self.ser = serial.Serial(self.port, self.baud, timeout=self.timeout,
                                     write_timeout=1, exclusive=None)
            # Drop stale boot text, but keep the input stream clean after opening.
            self.ser.reset_input_buffer()
            self.message.emit(f"USB подключён: {self.port}, {self.baud} бод. Ожидание данных…")
            self.mode.emit('WAIT')
            while self._running and self.ser and self.ser.is_open:
                raw = self.ser.readline()
                if not raw:
                    continue
                line = raw.decode('utf-8-sig', errors='replace').strip()
                if not line:
                    continue
                upper = line.upper()
                if upper.startswith(('CH0,', 'T0,H0', 'CHANNEL', 'BOOT:', 'ESP32')):
                    self.message.emit(f"Serial: {line[:160]}")
                    continue
                if upper.startswith(('ERROR', 'ERR', 'T_CAL', 'H_CAL', 'TCAL', 'HCAL')) or '_SHOW' in upper:
                    self.response.emit(line)
                    continue
                try:
                    with self._lock:
                        channels = self._pending[0] if self._pending else list(range(8))
                    samples = parse_compact_line(line, channels)
                    with self._lock:
                        if self._pending:
                            self._pending.popleft()
                    self._last_data = time.monotonic()
                    self.mode.emit('DEMAND' if channels != list(range(8)) or self._pending else 'ON')
                    self.samples.emit(samples)
                except Exception:
                    # Do not silently discard unknown lines: they are essential for protocol debugging.
                    self.response.emit(line)
        except serial.SerialException as exc:
            self.error.emit(f"Не удалось открыть/прочитать {self.port}: {exc}")
        except Exception as exc:
            self.error.emit(f"USB-поток: {exc}")
        finally:
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
            self.message.emit('USB поток остановлен')
            self.mode.emit('OFF')

    def write_command(self, command):
        if not self.ser or not self.ser.is_open:
            raise RuntimeError('Serial не подключён или порт ещё открывается')
        payload = (command.strip() + '\n').encode('utf-8')
        self.ser.write(payload)
        self.ser.flush()
        self.message.emit(f'>> {command.strip()}')

    def expect_response(self, channels):
        with self._lock:
            self._pending.append(list(channels))

    def stop(self):
        self._running = False
        if self.ser:
            try:
                self.ser.cancel_read()
                self.ser.close()
            except Exception:
                pass
        self.wait(2500)


class SerialClient(DeviceClient):
    def __init__(self, port, poll_interval=1.0, timeout=0.25, baud=115200):
        self.worker = SerialWorker(port, baud=baud, timeout=timeout)

    def start(self):
        self.worker.start()

    def stop(self):
        self.worker.stop()

    def get_values(self, channels):
        channels = list(channels)
        if not channels or any(ch < 0 or ch > 7 for ch in channels):
            raise ValueError('Каналы должны быть в диапазоне 0…7')
        self.worker.expect_response(channels)
        self.worker.write_command('/get_value[' + ','.join(map(str, channels)) + ']')

    def send_tcal(self, ch, idx, raw, ref):
        self.worker.write_command(f'/tcal[{ch},{idx},{raw:.6g},{ref:.6g}]')

    def send_hcal_point(self, ch, idx, raw, ref):
        self.worker.write_command(f'/hcal[{ch},{idx},{raw:.6g},{ref:.6g}]')

    def send_hcal2(self, ch, raw, ref):
        self.worker.write_command(f'/hcal2[{ch},{raw:.6g},{ref:.6g}]')


    def show_tcal(self, ch):
        self.worker.write_command(f'/tcal_show[{ch}]')

    def show_hcal(self, ch):
        self.worker.write_command(f'/hcal_show[{ch}]')

    def clear_tcal(self, ch):
        self.worker.write_command(f'/tcal_clear[{ch}]')

    def clear_hcal(self, ch):
        self.worker.write_command(f'/hcal_clear[{ch}]')
