import json

import pytest

from pipeline import openf1_race_laps


@pytest.mark.parametrize(('start', 'offset', 'local_date'), [
    ('2026-11-29T22:30:00+00:00', '03:00:00', '2026-11-30'),
    ('2026-11-29T22:30:00+00:00', '+03:00:00', '2026-11-30'),
    ('2026-11-29T01:30:00+00:00', '-03:00:00', '2026-11-28'),
    ('2026-11-29T16:00:00+00:00', '00:00:00', '2026-11-29'),
])
def test_race_bundle_uses_local_calendar_date(tmp_path, monkeypatch, start, offset, local_date):
    monkeypatch.setattr(openf1_race_laps, 'RAW_DIR', tmp_path)
    monkeypatch.setattr(openf1_race_laps, 'SEED_DIR', tmp_path)
    (tmp_path / 'races.json').write_text(json.dumps({'races': [
        {'round': 24, 'date': local_date},
    ]}))
    directory = tmp_path / 'openf1/year2026/round24'
    directory.mkdir(parents=True)
    bundle = {
        'sessions': [{'session_key': 1, 'year': 2026, 'session_name': 'Race',
                      'date_start': start, 'gmt_offset': offset}],
        'drivers': [{'driver_number': 12, 'name_acronym': 'ANT'}],
        'session_result': [{'driver_number': 12, 'number_of_laps': 1}],
        'pit': [], 'stints': [], 'race_control': [], 'position': [], 'weather': [],
        'laps': [{'driver_number': 12, 'lap_number': 1, 'date_start': start,
                  'lap_duration': 90, 'duration_sector_1': 30,
                  'duration_sector_2': 30, 'duration_sector_3': 30,
                  'st_speed': 300, 'is_pit_out_lap': False}],
    }
    for endpoint, rows in bundle.items():
        if endpoint != 'sessions':
            rows = [dict(row, session_key=1) for row in rows]
        (directory / f'{endpoint}.json').write_text(json.dumps(rows))
    laps = openf1_race_laps.load_openf1_race_laps(2026, 24)
    assert laps['Driver'].tolist() == ['ANT']
    assert laps['LapTime_seconds'].tolist() == [90]
    assert laps.attrs['lap_source'] == {'provider': 'OpenF1', 'session_key': 1}

    (tmp_path / 'races.json').write_text(json.dumps({'races': [
        {'round': 24, 'date': '2026-11-01'},
    ]}))
    with pytest.raises(ValueError, match='does not match'):
        openf1_race_laps.load_openf1_race_laps(2026, 24)
