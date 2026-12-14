import csv
from pathlib import Path

# Fixed wide format: one row per measurement block, one group of columns per channel.
FIELDS = ["timestamp_iso"] + [f"ch{i}_{v}" for i in range(8) for v in ("t", "h", "ah")]

class SampleCSVWriter:
    def __init__(self, path, flush_seconds=2):
        self.path = Path(path)
        self.flush_seconds = max(1, int(flush_seconds))
        self.file = None
        self.writer = None
        self._last_flush = 0.0

    def open(self, append=True):
        exists = self.path.exists() and self.path.stat().st_size > 0
        if exists and append:
            # Avoid silently appending rows to an older, incompatible CSV schema.
            with self.path.open("r", newline="", encoding="utf-8-sig") as check:
                old_header = next(csv.reader(check), [])
            if old_header != FIELDS:
                raise ValueError("У существующего CSV другая структура. Выберите новый файл.")
        self.file = self.path.open("a" if append else "w", newline="", encoding="utf-8")
        self.writer = csv.DictWriter(self.file, fieldnames=FIELDS, extrasaction="ignore")
        if not exists or not append:
            self.writer.writeheader()
            self.file.flush()
        self._last_flush = __import__("time").monotonic()
        return self

    def write(self, samples, source=None):
        if self.file is None:
            raise RuntimeError("CSV writer is not open")
        import time
        row = {"timestamp_iso": samples[0].ts.isoformat() if samples else ""}
        for sample in samples:
            row.update({f"ch{sample.ch}_t": sample.t,
                        f"ch{sample.ch}_h": sample.h,
                        f"ch{sample.ch}_ah": sample.ah})
        self.writer.writerow(row)
        if time.monotonic() - self._last_flush >= self.flush_seconds:
            self.flush()

    def flush(self):
        if self.file:
            self.file.flush()
            self._last_flush = __import__("time").monotonic()

    def close(self):
        if self.file:
            self.flush()
            self.file.close()
            self.file = self.writer = None
