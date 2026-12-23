import io
import json
from datetime import datetime, timedelta, timezone

from pipeline import weather_forecast


def test_failed_refresh_stops_the_pipeline(monkeypatch):
    monkeypatch.setattr(weather_forecast, 'run_weather_forecast', lambda _: {})
    assert weather_forecast.main(['--round', '20']) == 1


def test_successful_refresh_allows_the_pipeline(monkeypatch):
    monkeypatch.setattr(weather_forecast, 'run_weather_forecast', lambda _: {'round': 20})
    assert weather_forecast.main(['--round', '20']) == 0


def test_provider_outage_reuses_only_a_recent_forecast_for_the_round(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)

    def publish(round_num, age_hours):
        updated = (now - timedelta(hours=age_hours)).strftime('%Y-%m-%dT%H:%M:%SZ')
        (tmp_path / 'weather.json').write_text(json.dumps({'round': round_num, 'last_updated': updated}))

    monkeypatch.setattr(weather_forecast, 'WEB_DATA_DIR', tmp_path)
    monkeypatch.setattr(weather_forecast, 'fetch_weather', lambda *args: None)
    assert weather_forecast.main(['--round', '20']) == 1
    publish(20, 6)
    assert weather_forecast.main(['--round', '20']) == 0
    publish(20, 30)
    assert weather_forecast.main(['--round', '20']) == 1
    publish(19, 6)
    assert weather_forecast.main(['--round', '20']) == 1


def test_fetch_retries_a_timeout(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        if len(calls) < 3:
            raise TimeoutError('slow')
        return io.BytesIO(b'{"hourly": {}}')

    monkeypatch.setattr(weather_forecast, 'urlopen', urlopen)
    monkeypatch.setattr(weather_forecast.time, 'sleep', lambda seconds: None)
    assert weather_forecast.fetch_weather(0, 0, 'UTC', '2026-01-01', '2026-01-02') == {'hourly': {}}
    assert len(calls) == 3
