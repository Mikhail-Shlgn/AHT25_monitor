from datetime import datetime, timezone
import csv
from core.models import ChannelSample
from core.csv_writer import SampleCSVWriter, FIELDS

def test_wide_csv_fixed_schema_without_source_or_status(tmp_path):
    samples = [ChannelSample.create(i, 20+i, 40+i, ts=datetime.now(timezone.utc)) for i in range(8)]
    path = tmp_path / "wide.csv"
    writer = SampleCSVWriter(path).open()
    writer.write(samples, source="USB")
    writer.close()
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0].keys()) == FIELDS
    assert len(rows) == 1
    assert "source" not in rows[0]
    assert not any(key.endswith("_ok") or "status" in key for key in rows[0])
    assert rows[0]["ch7_t"] == "27"

def test_reject_incompatible_existing_csv(tmp_path):
    path = tmp_path / "old.csv"
    path.write_text("timestamp_iso,source,ch\n", encoding="utf-8")
    try:
        SampleCSVWriter(path).open(append=True)
    except ValueError:
        pass
    else:
        raise AssertionError("incompatible existing CSV should be rejected")
