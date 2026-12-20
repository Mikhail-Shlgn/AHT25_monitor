from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

@dataclass
class ChannelSample:
    ch: int
    t: Optional[float]
    h: Optional[float]
    ah: Optional[float]
    raw_t: Optional[float]
    raw_h: Optional[float]
    ok: bool
    ts: datetime

    @classmethod
    def create(cls, ch, t, h, raw_t=None, raw_h=None, ok=True, ts=None):
        from core.ah import absolute_humidity
        ts = ts or datetime.now(timezone.utc)
        ah = absolute_humidity(t, h) if t is not None and h is not None and ok else None
        return cls(ch, t, h, ah, raw_t, raw_h, bool(ok), ts)
