"""Parser for the ESP32 read-only HTTP telemetry endpoint."""
from core.models import ChannelSample


def parse_http_payload(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('channels'), list):
        raise ValueError('Некорректный ответ ESP32: отсутствует channels')
    by_ch = {}
    for item in payload['channels']:
        if not isinstance(item, dict):
            continue
        try:
            ch = int(item.get('ch', -1))
        except (TypeError, ValueError):
            continue
        if 0 <= ch <= 7:
            by_ch[ch] = item
    result = []
    for ch in range(8):
        item = by_ch.get(ch, {})
        t, h = item.get('t'), item.get('h')
        valid = bool(item.get('valid')) and t is not None and h is not None
        try:
            t = float(t) if valid else None
            h = float(h) if valid else None
            valid = valid and -80 <= t <= 120 and 0 <= h <= 100
        except (TypeError, ValueError):
            t = h = None
            valid = False
        result.append(ChannelSample.create(ch, t if valid else None, h if valid else None,
                                            raw_t=t if valid else None, raw_h=h if valid else None,
                                            ok=valid))
    return result
