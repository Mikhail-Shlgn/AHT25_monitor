import json
import queue
import time
import urllib.request
import urllib.error
from PySide2.QtCore import QThread, Signal
from core.wifi_protocol import parse_http_payload
from core.models import ChannelSample
from device_io.device_client import DeviceClient

class WiFiWorker(QThread):
    samples = Signal(list)
    message = Signal(str)
    error = Signal(str)
    mode = Signal(str)
    response = Signal(str)

    def __init__(self, ip, timeout=1.5, parent=None):
        super().__init__(parent)
        self.ip = ip.strip().replace('http://', '').replace('https://', '').rstrip('/')
        self.timeout = max(0.3, float(timeout))
        self._queue = queue.Queue()
        self._running = True

    def run(self):
        self.mode.emit('WIFI')
        self.message.emit(f'Wi-Fi: подключение к http://{self.ip}/data')
        url = f'http://{self.ip}/data'
        while self._running:
            try:
                channels = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if channels is None:
                break
            try:
                req = urllib.request.Request(url, headers={'Accept': 'application/json', 'Cache-Control': 'no-cache'})
                with urllib.request.urlopen(req, timeout=self.timeout) as response:
                    payload = json.loads(response.read().decode('utf-8'))
                self.samples.emit(parse_http_payload(payload))
                self.mode.emit('WIFI')
            except Exception as exc:
                self.error.emit(f'Wi-Fi HTTP: {exc}')
                self.mode.emit('WIFI ERROR')
                # Emit an invalid frame as well, so the desktop block state machine
                # can finish and the next scheduled poll can retry cleanly.
                self.samples.emit([ChannelSample.create(ch, None, None, ok=False) for ch in range(8)])
        self.mode.emit('OFF')
        self.message.emit('Wi-Fi поток остановлен')

    def request(self, channels):
        if not self._running:
            raise RuntimeError('Wi-Fi клиент остановлен')
        self._queue.put(list(channels))

    def stop(self):
        self._running = False
        self._queue.put(None)
        self.wait(2500)

class WiFiClient(DeviceClient):
    def __init__(self, ip, timeout=1.5):
        self.worker = WiFiWorker(ip, timeout)
    def start(self): self.worker.start()
    def stop(self): self.worker.stop()
    def get_values(self, channels):
        channels = list(channels)
        if not channels or any(ch < 0 or ch > 7 for ch in channels):
            raise ValueError('Каналы должны быть в диапазоне 0…7')
        self.worker.request(channels)
