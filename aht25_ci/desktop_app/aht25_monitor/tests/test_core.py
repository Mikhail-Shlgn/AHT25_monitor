import pytest
from core.ah import absolute_humidity, temperature_from_ah
from core.calibration import validate_points, interpolate
from device_io.serial_client import parse_csv_line, parse_demand_line

def test_ah_and_inverse():
    ah = absolute_humidity(23.0, 48.0)
    assert ah > 0
    assert temperature_from_ah(ah, 48.0) == pytest.approx(23.0, abs=1e-6)

def test_calibration_validation():
    validate_points([(0, 1), (10, 11)], -40, 85, 'T')
    with pytest.raises(ValueError): validate_points([(1, 2), (1, 3)], -40, 85, 'T')

def test_interpolate():
    assert interpolate(5, [(0, 10), (10, 20)]) == pytest.approx(15)

def test_serial_parser():
    line = ','.join([v for i in range(8) for v in ('23.0', '45.0')])
    result = parse_csv_line(line)
    assert len(result) == 8 and result[0].ch == 0 and result[7].h == 45
    assert not parse_csv_line(','.join(['--', '--'] * 8))[0].ok

def test_parser_rejects_bad_line():
    with pytest.raises(ValueError): parse_csv_line('1,2')

def test_demand_parser():
    samples = parse_demand_line('21.5,40.0,22.0,50.0', [0, 5])
    assert [s.ch for s in samples] == [0, 5]


def test_equalization_points_single_and_multi_point():
    from core.calibration import build_equalization_points
    one = {'t': {i: 20.0 + i for i in range(8)}, 'h': {i: 40.0 + i for i in range(8)}}
    result = build_equalization_points([one], 0, 't')
    assert result[1] == [(21.0, 20.0)]
    snaps = [
        {'t': {i: 18.0 + i for i in range(8)}, 'h': {i: 35.0 + i for i in range(8)}},
        {'t': {i: 22.0 + i for i in range(8)}, 'h': {i: 45.0 + i for i in range(8)}},
    ]
    result = build_equalization_points(snaps, 0, 'h')
    assert result[3] == [(38.0, 35.0), (48.0, 45.0)]


def test_equalization_rejects_duplicate_raw_values():
    from core.calibration import build_equalization_points
    a = {'t': {i: 20.0 for i in range(8)}, 'h': {i: 40.0 for i in range(8)}}
    b = {'t': {i: 21.0 for i in range(8)}, 'h': {i: (45.0 if i == 0 else 40.0) for i in range(8)}}
    import pytest
    with pytest.raises(ValueError, match='raw'):
        build_equalization_points([a, b], 0, 'h')
