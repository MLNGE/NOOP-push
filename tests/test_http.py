"""Tests for the NOOP Push capabilities endpoint."""

import types

from aiohttp.test_utils import make_mocked_request
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.storage import Store

import custom_components.noop_push.http as http_module
from custom_components.noop_push.http import (
    NoopPushView,
    _append_record_keys,
    _deduplicate_append_records,
)
from custom_components.noop_push import _logical_record_key
from custom_components.noop_push.sensor import _field_value, _rest_value


def test_logical_record_key_is_hashable():
    """Persisted records can be rebuilt during integration startup."""
    record = {
        "sourceId": "source",
        "deviceId": "device",
        "stream": "hrSample",
        "primaryKey": {"ts": 123},
        "payload": {"bpm": 60},
    }

    key = _logical_record_key(record)

    assert isinstance(key, str)
    assert {key: record}[key] == record


def test_field_value_accepts_legacy_metric_names():
    """Entity values work with both canonical and legacy payload names."""
    record = {"payload": {"distance": 1234, "avgRhr": 52}}

    assert _field_value(record, "distanceM") == 1234
    assert _field_value(record, "restingHr") == 52


def test_field_value_reads_charge_and_effort_protocol_metrics():
    """Read the protocol fields used for the app's Charge and Effort values."""
    record = {"payload": {"strain": 18, "recovery": 93}}

    assert _field_value(record, "recovery") == 93
    assert _field_value(record, "strain") == 18


def test_rest_value_matches_noop_sleep_score():
    """Calculate Rest using the NOOP app's daily sleep formula."""
    record = {
        "payload": {
            "totalSleepMin": 564.133333333333,
            "efficiency": 0.904591373135924,
            "deepMin": 111.5,
            "remMin": 183.95,
        }
    }

    assert _rest_value(record) == 93.09


def test_rest_value_requires_valid_sleep_metrics():
    """Do not publish Rest when required sleep metrics are unavailable."""
    assert _rest_value({"payload": {"totalSleepMin": 480}}) is None
    assert _rest_value({"payload": {"totalSleepMin": 0, "efficiency": 1, "deepMin": 60, "remMin": 60}}) is None


def test_sensor_precision_rounds_numeric_values():
    """Entity values use stable precision instead of raw protocol decimals."""
    from custom_components.noop_push.sensor import FIELD_PRECISION

    assert FIELD_PRECISION.get("recovery", 0) == 0
    assert FIELD_PRECISION.get("strain", 0) == 0
    assert FIELD_PRECISION["rest"] == 0
    assert FIELD_PRECISION["totalSleepMin"] == 1
    assert FIELD_PRECISION["avgHrv"] == 2


def test_append_record_keys_allow_existing_primary_keys():
    """Append batches use idempotent upsert semantics."""
    header = {"sourceId": "source", "deviceId": "device", "stream": "hrSample"}
    records = [{"key": {"ts": 123}, "data": {"bpm": 60}}]

    assert _append_record_keys(header, records) == [
        '["source","device","hrSample",{"ts":123}]'
    ]
    assert len(_deduplicate_append_records(header, records + records)) == 1


def _view(hass):
    entry = ConfigEntry(
        version=1,
        minor_version=1,
        domain="noop_push",
        title="NOOP Push",
        data={"token": "secret", "streams": ["hrSample"]},
        source="user",
        entry_id="entry",
        options={},
    )
    return NoopPushView(hass, entry, Store(hass, 1, "test"), "state-id")


async def test_get_capabilities(hass):
    """GET returns the configured capabilities."""
    request = make_mocked_request(
        "GET",
        "/api/noop/push",
        headers={
            "Authorization": "Bearer secret",
            "NOOP-Push-Accept-Version": "1.0",
        },
    )
    response = await _view(hass).get(request)
    assert response.status == 200
    assert response.body is not None
    assert b'"receiverStateId": "state-id"' in response.body


async def test_get_rejects_bad_token(hass):
    """GET rejects invalid credentials."""
    request = make_mocked_request(
        "GET",
        "/api/noop/push",
        headers={"Authorization": "Bearer wrong", "NOOP-Push-Accept-Version": "1.0"},
    )
    response = await _view(hass).get(request)
    assert response.status == 401


def _stored(stream, primary_key, payload=None):
    return {
        "sourceId": "source",
        "deviceId": "source",
        "stream": stream,
        "primaryKey": primary_key,
        "payload": payload or {},
        "endCursor": None,
        "batchId": "batch",
    }


def _stored_records(*records):
    return {
        http_module._record_key(record, {"key": record["primaryKey"]}): record
        for record in records
    }


def test_prune_storage_enforces_retention_and_keeps_latest(monkeypatch):
    """Expired append rows go, the row behind a sensor stays, other streams stay."""
    now = 1_000_000.0
    old = _stored("hrSample", {"ts": now - 40 * 86400}, {"bpm": 50})
    recent = _stored("hrSample", {"ts": now - 3600}, {"bpm": 60})
    stale_latest = _stored("battery", {"ts": now - 90 * 86400}, {"soc": 10})
    daily = _stored("dailyMetric", {"day": "2020-01-01"}, {"steps": 1})
    records = _stored_records(old, recent, stale_latest, daily)
    data = {
        "records": records,
        "latest": {"source|source|battery": stale_latest},
        "acknowledgements": {},
    }
    monkeypatch.setattr(http_module, "MAX_APPEND_RECORDS", 2000)

    http_module._prune_storage(data, 30, now)

    assert http_module._stored_record_key(old) not in records
    assert http_module._stored_record_key(recent) in records
    assert http_module._stored_record_key(stale_latest) in records
    assert http_module._stored_record_key(daily) in records


def test_prune_storage_keeps_only_latest_when_retention_disabled(monkeypatch):
    """Retention 0 keeps only the rows currently backing entities."""
    now = 2_000_000.0
    older = _stored("hrSample", {"ts": now - 100}, {"bpm": 50})
    newest = _stored("hrSample", {"ts": now - 10}, {"bpm": 60})
    records = _stored_records(older, newest)
    data = {
        "records": records,
        "latest": {"source|source|hrSample": newest},
        "acknowledgements": {},
    }
    monkeypatch.setattr(http_module, "MAX_APPEND_RECORDS", 2000)

    http_module._prune_storage(data, 0, now)

    assert list(records) == [http_module._stored_record_key(newest)]


def test_prune_storage_caps_append_rows(monkeypatch):
    """A high-frequency sender cannot grow the store without bound."""
    now = 3_000_000.0
    monkeypatch.setattr(http_module, "MAX_APPEND_RECORDS", 2)
    rows = [
        _stored("hrSample", {"ts": now - offset}, {"bpm": offset})
        for offset in (50, 40, 30, 20, 10)
    ]
    records = _stored_records(*rows)
    data = {
        "records": records,
        "latest": {"source|source|hrSample": rows[-1]},
        "acknowledgements": {},
    }

    http_module._prune_storage(data, 30, now)

    assert set(records) == {
        http_module._stored_record_key(rows[3]),
        http_module._stored_record_key(rows[4]),
    }


def test_prune_storage_caps_acknowledgements(monkeypatch):
    """Batch acknowledgements only need to cover recent retries."""
    monkeypatch.setattr(http_module, "MAX_ACKNOWLEDGEMENTS", 2)
    data = {
        "records": {},
        "acknowledgements": {"a": {}, "b": {}, "c": {}, "d": {}},
    }

    http_module._prune_storage(data, 30, 4_000_000.0)

    assert list(data["acknowledgements"]) == ["c", "d"]


def test_update_latest_only_advances_matching_scopes():
    """Append batches update their own scopes and never regress a newer value."""
    older = _stored("hrSample", {"ts": 10}, {"bpm": 50})
    newer = _stored("hrSample", {"ts": 20}, {"bpm": 60})
    battery = _stored("battery", {"ts": 5}, {"soc": 40})
    latest = {"source|source|battery": battery}

    http_module._update_latest(latest, [newer])
    http_module._update_latest(latest, [older])

    assert latest["source|source|hrSample"] is newer
    assert latest["source|source|battery"] is battery


def test_refresh_scope_latest_falls_back_after_window_deletion():
    """Replacing a day's metrics restores the previous day as latest."""
    first = _stored("dailyMetric", {"day": "2026-11-29"}, {"steps": 1})
    second = _stored("dailyMetric", {"day": "2026-11-30"}, {"steps": 2})
    records = _stored_records(first, second)
    latest = {"source|source|dailyMetric": second}
    del records[http_module._stored_record_key(second)]

    http_module._refresh_scope_latest(
        latest, records, "source", "source", "dailyMetric"
    )

    assert latest["source|source|dailyMetric"] is first


def test_maybe_prune_triggers_when_store_exceeds_row_threshold(monkeypatch):
    """A fast backfill is trimmed before the five-minute timer fires."""
    now = 5_000_000.0
    monkeypatch.setattr(http_module, "time", types.SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(http_module, "PRUNE_RECORD_THRESHOLD", 3)
    monkeypatch.setattr(http_module, "MAX_APPEND_RECORDS", 2000)
    rows = [
        _stored("hrSample", {"ts": now - offset}, {"bpm": offset})
        for offset in (4, 3, 2, 1)
    ]
    data = {
        "records": _stored_records(*rows),
        "latest": {},
        "acknowledgements": {},
        "prunedAt": now - 1,
    }
    view = http_module.NoopPushView(
        None,
        types.SimpleNamespace(options={}, data={"retention_days": 0}),
        None,
        "state-id",
    )

    view._maybe_prune(data)

    assert data["records"] == {}
