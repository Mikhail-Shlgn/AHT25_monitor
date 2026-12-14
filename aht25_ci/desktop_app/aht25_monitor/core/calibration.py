import json
from pathlib import Path


def validate_points(points, low, high, label):
    if len(points) > 5:
        raise ValueError(f'{label}: допускается не более 5 точек')
    last_raw = None
    for raw, ref in points:
        if not (low <= ref <= high):
            raise ValueError(f'{label}: ref={ref} вне диапазона {low}…{high}')
        if last_raw is not None and raw <= last_raw:
            raise ValueError(f'{label}: raw должен строго возрастать')
        last_raw = raw


def interpolate(value, points):
    if value is None or not points: return value
    pts = sorted((float(a), float(b)) for a, b in points)
    if len(pts) == 1: return value + (pts[0][1] - pts[0][0])
    if value <= pts[0][0]: a, b = pts[0], pts[1]
    elif value >= pts[-1][0]: a, b = pts[-2], pts[-1]
    else:
        for i in range(len(pts)-1):
            if pts[i][0] <= value <= pts[i+1][0]: a, b = pts[i], pts[i+1]; break
    return a[1] + (value-a[0]) * (b[1]-a[1]) / (b[0]-a[0])


class CalibrationProfile:
    def __init__(self, device_id='default'):
        self.device_id = device_id
        self.channels = {i: {'t': [], 'h': []} for i in range(8)}

    @property
    def path(self): return Path(f'calib_{self.device_id}.json')

    def save(self):
        clean = {int(ch): {'t': cfg.get('t', []), 'h': cfg.get('h', []), 'offset_ah': cfg.get('offset_ah', 0.0)} for ch, cfg in self.channels.items()}
        self.path.write_text(json.dumps({'device_id': self.device_id, 'channels': clean}, indent=2, ensure_ascii=False), encoding='utf-8')

    def load(self):
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding='utf-8'))
            for key, value in data.get('channels', {}).items():
                ch = int(key)
                if 0 <= ch < 8:
                    self.channels[ch] = {'t': value.get('t', []), 'h': value.get('h', []), 'offset_ah': value.get('offset_ah', 0.0)}
        return self


def build_equalization_points(snapshots, reference_channel, kind, target_channels=None):
    """Build raw->reference points; missing/invalid channels are skipped, not overwritten."""
    if not 0 <= int(reference_channel) < 8:
        raise ValueError('Эталонный канал должен быть в диапазоне 0…7')
    if kind not in ('t', 'h'):
        raise ValueError("kind должен быть 't' или 'h'")
    if not 1 <= len(snapshots) <= 5:
        raise ValueError('Для приравнивания требуется от 1 до 5 точек')
    ref = int(reference_channel)
    targets = [int(ch) for ch in (target_channels if target_channels is not None else range(8)) if int(ch) != ref]
    result = {}
    low, high = (-40, 85) if kind == 't' else (0, 100)
    for ch in targets:
        points = []
        for snap in snapshots:
            try:
                raw = float(snap[kind][ch])
                target = float(snap[kind][ref])
            except (KeyError, TypeError, ValueError):
                continue
            if not (low <= raw <= high and low <= target <= high):
                continue
            points.append((raw, target))
        if points:
            points.sort(key=lambda pair: pair[0])
            validate_points(points, low, high, f'CH{ch} {kind.upper()}')
        result[ch] = points
    return result
