"""7.9.2 B5: consumption over a period - energy (kWh), never power.

Synthetic recorder histories: an energy meter (increases, with a reset), a
power sensor (integrated, "geschätzt aus der Leistung"), the ranking of
the three largest consumers, costs only with a configured price, "gerade"
stays power in W, no recorder -> honest answer.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

import _ha_stub
from _testhaus import PUSH_OPTIONS, HouseConversation, house_entities

_ha_stub.install()


def _house(monkeypatch, tmp_path, samples, options=None):
    import homeintent.controllers.insights as insights

    house = HouseConversation(monkeypatch, tmp_path=tmp_path, options={**PUSH_OPTIONS, **(options or {})})

    def reader(hass):
        async def read(entity_id, start, end):
            if samples is None:
                return None
            rows = samples.get(entity_id, [])
            return [(max(moment, start), value) for moment, value in rows if moment <= end]
        return read

    monkeypatch.setattr(insights, "samples_reader", reader)
    return house


def _today(hour: int, minute: int = 0) -> datetime:
    from homeassistant.util import dt as dt_util

    return dt_util.now().replace(hour=hour, minute=minute, second=0, microsecond=0)


def _power(start_hour: int, watts: float, hours: float) -> list[tuple[datetime, float]]:
    """A device drawing ``watts`` for ``hours`` from ``start_hour`` today."""
    begin = _today(0)
    on = _today(start_hour)
    return [(begin, 0.0), (on, watts), (on + timedelta(hours=hours), 0.0)]


@pytest.fixture
def frozen_now(monkeypatch):
    from homeassistant.util import dt as dt_util

    fixed = datetime(2026, 10, 6, 23, 0, tzinfo=dt_util.now().tzinfo)
    monkeypatch.setattr(dt_util, "now", lambda *args: fixed)
    return fixed


@pytest.mark.parametrize("question", [
    "Wie viel Strom hat die Waschmaschine heute verbraucht?",
    "Wieviel Energie hat die Waschmaschine heute gebraucht?",
    "Wie viel Strom hat heute die Waschmaschine verbraucht?",
])
def test_device_from_power_is_estimated(monkeypatch, tmp_path, frozen_now, question):
    house = _house(monkeypatch, tmp_path, {"sensor.leistung_waschmaschine": _power(8, 2000, 1.5)})
    speech = house.say(question).speech
    assert speech == "Die Waschmaschine hat heute etwa 3 kWh verbraucht (geschätzt aus der Leistung).", speech


@pytest.mark.parametrize(("question", "label"), [
    ("Wie viel Energie haben wir heute verbraucht?", "Heute"),
    ("Wie viel Strom hat das Haus gestern verbraucht?", "Gestern"),
    ("Wie viel Strom haben wir diese Woche verbraucht?", "Diese Woche"),
])
def test_house_meter_with_reset(monkeypatch, tmp_path, frozen_now, question, label):
    start = frozen_now - timedelta(days=8)
    rows = [(start + timedelta(hours=index), 100.0 + index * 0.5) for index in range(24 * 9)]
    house = _house(monkeypatch, tmp_path, {"sensor.energiezaehler": rows})
    speech = house.say(question).speech
    assert speech.startswith(f"{label} wurden ") and "kWh verbraucht (Energiezähler)" in speech, speech
    assert "geschätzt" not in speech


def test_meter_reset_is_no_negative_consumption():
    from homeintent.energy_query import consumption_kwh
    from _testhaus import house_entities

    meter = next(e for e in house_entities() if e.entity_id == "sensor.energiezaehler")
    t = datetime(2026, 10, 6, 0, 0)
    samples = [(t, 10.0), (t + timedelta(hours=1), 12.0), (t + timedelta(hours=2), 0.5), (t + timedelta(hours=3), 1.5)]
    assert consumption_kwh(meter, samples, t + timedelta(hours=4)) == pytest.approx(2.0 + 0.5 + 1.0)


@pytest.mark.parametrize("question", [
    "Was hat heute am meisten verbraucht?", "Was hat heute am meisten Strom verbraucht?",
    "Welches Gerät hat heute am meisten verbraucht?",
])
def test_ranking_in_kwh(monkeypatch, tmp_path, frozen_now, question):
    samples = {
        "sensor.leistung_waschmaschine": _power(8, 2000, 1.5),
        "sensor.leistung_trockner": _power(10, 2500, 2.0),
        "sensor.leistung_kaffeemaschine": _power(7, 1000, 0.25),
        "sensor.stromverbrauch_haus": _power(0, 400, 20),
    }
    speech = _house(monkeypatch, tmp_path, samples).say(question).speech
    assert speech.startswith("Heute am meisten verbraucht: Trockner 5 kWh, Waschmaschine 3 kWh und Kaffeemaschine"), speech
    assert " W" not in speech.replace("Waschmaschine", "") and "Haus" not in speech


def test_costs_only_with_a_price(monkeypatch, tmp_path, frozen_now):
    samples = {"sensor.leistung_waschmaschine": _power(8, 2000, 1.5)}
    question = "Wie viel Strom hat die Waschmaschine heute gekostet?"
    without = _house(monkeypatch, tmp_path, samples).say(question).speech
    assert "€" not in without, without
    priced = _house(monkeypatch, tmp_path / "p", samples, {"energy_price": 0.32}).say(question).speech
    assert "Das sind etwa 0,96 €." in priced, priced


@pytest.mark.parametrize("question", [
    "Wie viel verbraucht die Waschmaschine gerade?", "Wie viel Strom zieht die Waschmaschine gerade?",
    "Wie viel verbraucht die Waschmaschine aktuell?",
    "Wie viel Strom verbraucht die Waschmaschine?",
    "wieviel strom zieht die waschmaschine",
    "Wie viel Strom braucht meine Waschmaschine?",
    "Wie viel Strom braucht meine Waschmaschine gerade?",
    "Wie viel Strom zieht unsere Waschmaschine?",
])
def test_now_stays_power(monkeypatch, tmp_path, question):
    turn = _house(monkeypatch, tmp_path, {}).say(question)
    assert turn.speech == "Die Waschmaschine verbraucht gerade 1840 Watt.", turn.speech
    assert not turn.calls


@pytest.mark.parametrize("question", [
    "Wie viel Strom verbraucht die Waschmaschine heute?",
    "Wie viel Strom hat die Waschmaschine verbraucht?",
    "Wie viel Energie verbraucht die Waschmaschine?",
    "Wie viel Strom verbraucht die Waschmaschine pro Waschgang?",
    "Wie viel Strom braucht meine Waschmaschine heute?",
    "Wie viel Strom braucht meine unbekannte Waschmaschine?",
    "Wie viel Strom verbraucht die Waschmaschine und schalte das Licht aus?",
])
def test_implicit_live_power_requires_an_unqualified_present_question(question):
    from homeintent.energy_query import current_power_answer

    assert current_power_answer(question, house_entities()) is None


@pytest.mark.parametrize("question", [
    "Wie viele Kilowattstunden verbraucht die Waschmaschine gerade?",
    "Wie viel kWh verbraucht die Waschmaschine aktuell?",
    "Wie viel Strom verbraucht die Waschmaschine gerade in kWh?",
])
def test_current_power_does_not_answer_explicit_energy_units(question):
    from homeintent.energy_query import current_power_answer

    assert current_power_answer(question, house_entities()) is None


@pytest.mark.parametrize("question", [
    "Was hat die Waschmaschine gerade verbraucht?",
    "Wie viel Strom hat meine Waschmaschine gerade verbraucht?",
    "Wie viel Strom verbraucht die Waschmaschine gerade diese Woche?",
    "Wie viel Strom verbraucht die Waschmaschine gerade heute?",
])
def test_current_power_does_not_answer_energy_over_time(monkeypatch, tmp_path, question):
    from homeintent.energy_query import current_power_answer

    assert current_power_answer(question, house_entities()) is None
    turn = _house(monkeypatch, tmp_path, {}).say(question)
    assert "1840 Watt" not in turn.speech
    assert not turn.calls


def test_implicit_live_power_requires_a_unique_power_sensor():
    from homeintent.energy_query import current_power_answer

    entities = house_entities()
    meter = next(entity for entity in entities if entity.entity_id == "sensor.leistung_waschmaschine")
    question = "Wie viel Strom verbraucht die Waschmaschine?"
    assert current_power_answer(question, [replace(meter, device_class="energy", unit="kWh")]) is None
    assert current_power_answer(question, [meter, replace(meter, entity_id="sensor.leistung_waschmaschine_2")]) is None


@pytest.mark.parametrize(("aliases", "matches"), [
    (("Leistung Waschmaschine", "Keller"), False),
    (("Keller Waschmaschine",), False),
    (("Leistung Waschmaschine Keller",), True),
])
def test_implicit_live_power_matches_contiguous_words_in_one_name(aliases, matches):
    from homeintent.energy_query import current_power_answer

    meter = next(entity for entity in house_entities() if entity.entity_id == "sensor.leistung_waschmaschine")
    meter = replace(meter, aliases=aliases)
    answer = current_power_answer("Wie viel Strom verbraucht die Waschmaschine Keller?", [meter])
    assert (answer is not None) is matches


@pytest.mark.parametrize(("aliases", "matches"), [
    (("Leistung Waschmaschine", "Keller"), False),
    (("Waschmaschine Keller",), True),
])
def test_explicit_live_power_matches_words_in_one_name(aliases, matches):
    from homeintent.energy_query import current_power_answer

    meter = next(entity for entity in house_entities() if entity.entity_id == "sensor.leistung_waschmaschine")
    meter = replace(meter, aliases=aliases)
    answer = current_power_answer("Wie viel Strom verbraucht die Waschmaschine Keller gerade?", [meter])
    assert (answer is not None) is matches


@pytest.mark.parametrize("state", ["unavailable", "NaN", "Infinity", "-Infinity", "1e999"])
def test_current_power_reports_invalid_measurement_as_unavailable(state):
    from homeintent.energy_query import current_power_answer

    meter = next(entity for entity in house_entities() if entity.entity_id == "sensor.leistung_waschmaschine")
    answer = current_power_answer(
        "Wie viel Strom verbraucht die Waschmaschine?", [replace(meter, state=state)]
    )
    assert answer == f"{meter.friendly_name} meldet gerade keinen Wert."


def test_without_recorder_is_honest(monkeypatch, tmp_path, frozen_now):
    speech = _house(monkeypatch, tmp_path, None).say("Wie viel Strom hat die Waschmaschine heute verbraucht?").speech
    assert "Recorder" in speech and "rate ich nicht" in speech


def test_without_samples_is_honest(monkeypatch, tmp_path, frozen_now):
    speech = _house(monkeypatch, tmp_path, {}).say("Wie viel Strom hat die Waschmaschine heute verbraucht?").speech
    assert "keine Verlaufsdaten" in speech, speech


@pytest.mark.parametrize("text", [
    "Sag mir Bescheid, wenn der Stromverbrauch heute über 10 kWh liegt.",
    "Wenn die Waschmaschine heute mehr als 2 kWh verbraucht hat, sag mir Bescheid.",
])
def test_monitoring_requests_are_no_questions(text):
    from homeintent.energy_query import parse_energy_query

    assert parse_energy_query(text, datetime(2026, 10, 6, 12, 0)) is None


@pytest.mark.parametrize(("prefs", "price"), [
    ({"energy_sources": [{"type": "grid", "flow_from": [{"number_energy_price": 0.32}]}]}, 0.32),
    ({"energy_sources": [{"type": "grid", "number_energy_price": 0.29}]}, 0.29),
    ({"energy_sources": [{"type": "grid", "flow_from": [
        {"number_energy_price": 0.32}, {"number_energy_price": 0.21}]}]}, None),  # two tariffs: never guessed
    ({"energy_sources": [{"type": "grid", "flow_from": [{"number_energy_price": None}]}]}, None),
    ({"energy_sources": [{"type": "solar"}]}, None),
    (None, None),
])
def test_energy_dashboard_price(prefs, price):
    """Without the option the one fixed grid price of the HA energy
    dashboard gives the costs; several prices or none give no costs."""
    from homeintent.energy_query import fixed_grid_price

    assert fixed_grid_price(prefs) == price


@pytest.mark.parametrize("question", [
    "Was war gestern der höchste Wert vom Stromverbrauch Haus?",
    "Wie hoch war gestern der Stromverbrauch im Mittel?",
    "Was war der niedrigste Stromverbrauch gestern?",
    "Wie hoch war der durchschnittliche Stromverbrauch diese Woche?",
])
def test_statistics_questions_stay_history_statistics(question):
    """Live scenario stat-mean: a statistics question about the power
    sensor is no consumption question (kWh) - the history statistics
    answer it as before."""
    from homeintent.energy_query import parse_energy_query

    assert parse_energy_query(question, datetime(2026, 10, 6, 12)) is None


@pytest.mark.parametrize("suffix", ["", " gerade"])
@pytest.mark.parametrize(("device_class", "unit"), [("energy", "W"), ("power", "kWh")])
def test_live_power_excludes_sensors_with_energy_metadata(suffix, device_class, unit):
    from homeintent.energy_query import current_power_answer

    meter = next(entity for entity in house_entities() if entity.entity_id == "sensor.leistung_waschmaschine")
    conflicting = replace(
        meter, entity_id="sensor.waschmaschine_conflicting", state="19", device_class=device_class, unit=unit,
    )
    question = f"Wie viel Strom verbraucht die Waschmaschine{suffix}?"

    assert current_power_answer(question, [conflicting]) is None
    for sensors in ([meter, conflicting], [conflicting, meter]):
        assert current_power_answer(question, sensors) == "Die Waschmaschine verbraucht gerade 1840 Watt."
