from core.wifi_protocol import parse_http_payload


def test_parse_wifi_json_all_channels_and_invalid_sensor():
    payload = {'channels': [
        {'ch': i, 'valid': i != 3, 't': 20.0 + i if i != 3 else None,
         'h': 40.0 + i if i != 3 else None} for i in range(8)
    ]}
    samples = parse_http_payload(payload)
    assert len(samples) == 8
    assert samples[0].t == 20.0 and samples[0].h == 40.0
    assert samples[3].ok is False and samples[3].t is None


def test_wifi_parser_rejects_missing_channels():
    try:
        parse_http_payload({'data': []})
    except ValueError:
        pass
    else:
        raise AssertionError('missing channels must be rejected')
