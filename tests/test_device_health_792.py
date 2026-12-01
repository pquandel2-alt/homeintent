"""7.9.2 B3: batteries and unreachable devices.

* questions (no "Ja"): "Welche Batterien sind schwach?", "… unter 30 %",
  "Welche Geräte sind nicht erreichbar?" - only released sensors and actors,
  never helpers or scenes whose state is ``unknown`` (that was 7.9.1's
  answer: it listed buttons, scenes and phones);
* monitoring: "Melde dich, wenn ein Gerät nicht mehr erreichbar ist" /
  "… wenn der Bewegungsmelder im Flur ausfällt" - state ``unavailable`` for
  at least 10 minutes (said in the preview), the preview names the count,
  the push names the device; a restart never floods;
* report: "Sag mir jeden Sonntag, welche Batterien unter 30 % sind" - a
  recurring automation whose push lists the batteries at run time.

Effects are checked with ``tests/_ha_sim.py``.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from _ha_sim import World, for_trigger_fires, render_message, run
from _testhaus import PUSH_OPTIONS, HouseConversation, house_entities, offers_setup


def _house(monkeypatch, tmp_path, entities=None) -> HouseConversation:
    return HouseConversation(monkeypatch, entities, tmp_path=tmp_path, options=PUSH_OPTIONS)


def _batteries():
    return {e.entity_id: e for e in house_entities() if e.device_class == "battery"}


@pytest.mark.parametrize("question", [
    "Welche Batterien sind schwach?", "Welche Akkus muss ich wechseln?", "Sind Batterien fast leer?",
    "Welche Batterie ist schwach?", "Zeig mir die schwachen Batterien.",
])
def test_weak_batteries(monkeypatch, tmp_path, question):
    turn = _house(monkeypatch, tmp_path).say(question)
    assert turn.speech == (
        "Unter 20 % liegen Batterie Rauchmelder oben (9 %) und Batterie Fenstersensor Bad (14 %)."
    ), turn.speech
    assert turn.calls == []


@pytest.mark.parametrize(("limit", "expected"), [(10, 1), (30, 2), (70, 3), (95, 4)])
@pytest.mark.parametrize("frame", ["Welche Batterien sind unter {n} Prozent?", "Welche Akkus liegen unter {n} %?"])
def test_batteries_below_a_spoken_limit(monkeypatch, tmp_path, limit, expected, frame):
    turn = _house(monkeypatch, tmp_path).say(frame.format(n=limit))
    values = sorted(float(e.state) for e in _batteries().values())
    assert sum(1 for value in values if value < limit) == expected
    assert turn.speech.startswith(f"Unter {limit} %"), turn.speech
    assert turn.speech.count("(") == expected


def test_no_weak_battery(monkeypatch, tmp_path):
    entities = [replace(e, state="80") if e.device_class == "battery" else e for e in house_entities()]
    turn = _house(monkeypatch, tmp_path, entities).say("Welche Batterien sind schwach?")
    assert turn.speech.startswith("Keine Batterie liegt unter 20 %; am niedrigsten"), turn.speech


@pytest.mark.parametrize("state", ["NaN", "inf", "-inf", "-1", "101", "unavailable"])
def test_invalid_battery_measurement_is_reported_as_missing(monkeypatch, tmp_path, state):
    battery = next(iter(_batteries().values()))
    turn = _house(monkeypatch, tmp_path, [replace(battery, state=state)]).say("Welche Batterien sind schwach?")
    assert turn.speech == f"Keine Batterie meldet gerade einen Wert. Keinen Wert melden: {battery.friendly_name}."
    assert turn.calls == []


@pytest.mark.parametrize("question", [
    "Welche Geräte sind nicht erreichbar?", "Ist etwas offline?", "Welche Geräte sind ausgefallen?",
    "Welche Sensoren sind nicht verfügbar?",
])
def test_unreachable_devices(monkeypatch, tmp_path, question):
    entities = [
        replace(e, state="unavailable") if e.entity_id in {"binary_sensor.bewegung_flur", "light.stehlampe"} else e
        for e in house_entities()
    ]
    turn = _house(monkeypatch, tmp_path, entities).say(question)
    assert turn.speech == "Nicht erreichbar sind: Bewegungsmelder Flur und Stehlampe.", turn.speech


def test_unknown_helpers_are_no_unreachable_devices(monkeypatch, tmp_path):
    turn = _house(monkeypatch, tmp_path).say("Welche Geräte sind nicht erreichbar?")
    assert "alle " in turn.speech and "Geräte sind erreichbar" in turn.speech, turn.speech


# --- monitoring -------------------------------------------------------------

@pytest.mark.parametrize("frame", ["Melde dich, wenn {e}.", "Sag mir Bescheid, sobald {e}.", "Wenn {e}, benachrichtige mich."])
@pytest.mark.parametrize("event", [
    "ein Gerät nicht mehr erreichbar ist", "irgendein Gerät ausfällt", "ein Gerät offline geht",
])
def test_any_device_unreachable(monkeypatch, tmp_path, frame, event):
    house = _house(monkeypatch, tmp_path)
    preview = house.say(frame.format(e=event)).speech
    devices = [e for e in house_entities() if e.domain in {
        "sensor", "binary_sensor", "light", "switch", "cover", "climate", "fan", "lock", "valve",
        "media_player", "vacuum", "lawn_mower", "humidifier", "water_heater", "alarm_control_panel",
        "camera", "assist_satellite",
    }]
    assert f"eines der {len(devices)} Geräte länger als 10 Minuten nicht erreichbar" in preview, preview
    house.say("Ja.")
    [automation] = house.automations()
    [trigger] = automation["triggers"]
    assert trigger["to"] == ["unavailable"] and trigger["for"] == {"seconds": 600}
    assert len(trigger["entity_id"]) == len(devices)
    names = {e.entity_id: e.friendly_name for e in house_entities()}
    states = {e.entity_id: e.state for e in house_entities()}
    states["light.stehlampe"] = "unavailable"
    world = World(states, since={"light.stehlampe": 601}, names=names)
    assert for_trigger_fires(automation, world, "light.stehlampe")
    [sent] = run(automation["actions"], world, trigger_entity="light.stehlampe")
    assert sent.message == "Stehlampe ist seit 10 Minuten nicht erreichbar."


@pytest.mark.parametrize("event", [
    "der Bewegungsmelder im Flur ausfällt", "der Bewegungsmelder im Flur nicht mehr erreichbar ist",
    "der Bewegungsmelder im Flur länger als 30 Minuten nicht erreichbar ist",
])
def test_one_device_unreachable(monkeypatch, tmp_path, event):
    house = _house(monkeypatch, tmp_path)
    preview = house.say(f"Sag mir Bescheid, wenn {event}.").speech
    assert "Bewegungsmelder Flur länger als" in preview and "nicht erreichbar" in preview, preview
    house.say("Ja.")
    [automation] = house.automations()
    assert automation["triggers"][0]["entity_id"] == "binary_sensor.bewegung_flur"
    expected = 1800 if "30 Minuten" in event else 600
    assert automation["triggers"][0]["for"] == {"seconds": expected}


def test_a_restart_does_not_flood(monkeypatch, tmp_path):
    """After a restart every device passes through ``unavailable``; the
    minimum time counts from the restart: devices back within it send
    nothing, one still gone after it sends exactly one push."""
    house = _house(monkeypatch, tmp_path)
    house.say("Melde dich, wenn ein Gerät nicht mehr erreichbar ist.")
    house.say("Ja.")
    [automation] = house.automations()
    ids = automation["triggers"][0]["entity_id"]
    names = {e.entity_id: e.friendly_name for e in house_entities()}
    normal = {e.entity_id: e.state for e in house_entities()}
    # 30 s after the restart: all back except the hallway detector.
    states = dict(normal)
    states["binary_sensor.bewegung_flur"] = "unavailable"
    since = {entity: 30 for entity in ids}
    world = World(states, since=since, names=names)
    assert [entity for entity in ids if for_trigger_fires(automation, world, entity)] == []
    # 11 minutes after the restart.
    world = World(states, since={entity: 660 for entity in ids}, names=names)
    fired = [entity for entity in ids if for_trigger_fires(automation, world, entity)]
    assert fired == ["binary_sensor.bewegung_flur"]


# --- report -----------------------------------------------------------------

@pytest.mark.parametrize("schedule", ["jeden Sonntag um 10 Uhr", "sonntags um 10 Uhr", "an jedem Sonntag um 10 Uhr"])
@pytest.mark.parametrize("question", ["welche Batterien unter 30 Prozent sind", "welche Batterien unter 30 % liegen"])
def test_battery_report(monkeypatch, tmp_path, schedule, question):
    house = _house(monkeypatch, tmp_path)
    preview = house.say(f"Sag mir {schedule}, {question}.").speech
    assert "10:00 Uhr" in preview and "Sonntag" in preview and "Batterien unter 30 %" in preview, preview
    house.say("Ja.")
    [automation] = house.automations()
    assert automation["triggers"] == [{"trigger": "time", "at": "10:00:00"}]
    world = World({e.entity_id: e.state for e in house_entities()})
    [sent] = run(automation["actions"], world)
    assert sent.message == "Batterien unter 30 %: Batterie Rauchmelder oben (9 %), Batterie Fenstersensor Bad (14 %)"
    for entity in _batteries():
        world.states[entity] = "90"
    [sent] = run(automation["actions"], world)
    assert sent.message == "Keine Batterie liegt unter 30 %."


def test_battery_report_skips_out_of_range_values_in_preview_and_template():
    from homeintent.device_health import parse_health_report, report_message

    report = parse_health_report("Sag mir sonntags um 10 Uhr, welche Batterien unter 120 Prozent liegen.")
    assert report is not None
    empty, full, invalid, *_ = _batteries().values()
    batteries = [
        replace(empty, state="0"),
        replace(full, state="100"),
        replace(invalid, state="101"),
    ]
    message = report_message(report, batteries)
    assert message is not None
    preview, template = message
    expected = f"Batterien unter 120 %: {empty.friendly_name} (0 %), {full.friendly_name} (100 %). 1 Batterie ohne gültigen Messwert."
    assert preview == expected
    assert render_message(template, World({battery.entity_id: battery.state for battery in batteries})) == expected


def test_report_without_time_asks(monkeypatch, tmp_path):
    house = _house(monkeypatch, tmp_path)
    question = house.say("Sag mir jeden Sonntag, welche Batterien schwach sind.").speech
    assert question.startswith("Um wie viel Uhr"), question
    preview = house.say("um 9 Uhr").speech
    assert "09:00 Uhr" in preview and "Batterien unter 20 %" in preview, preview


def test_a_report_is_never_answered_now(monkeypatch, tmp_path):
    # 7.9.3 A5: the preview names a real example of the report instead of
    # "<Liste>" - the current batteries appear only as that example inside
    # the preview, which still waits for "Ja"; nothing is answered or sent.
    turn = _house(monkeypatch, tmp_path).say("Sag mir jeden Sonntag um 10 Uhr, welche Batterien unter 30 Prozent sind.")
    assert offers_setup(turn.speech)
    assert "zum Beispiel „Batterien unter 30 %: Batterie Rauchmelder oben (9 %), " \
        "Batterie Fenstersensor Bad (14 %)“" in turn.speech, turn.speech
    assert turn.speech.count("Batterie Rauchmelder oben (9 %)") == 1
    assert not [call for call in turn.calls if call[0] == "notify"]


def test_unreachable_report(monkeypatch, tmp_path):
    house = _house(monkeypatch, tmp_path)
    preview = house.say("Sag mir werktags um 7 Uhr, welche Geräte nicht erreichbar sind.").speech
    # 7.9.3 A5: a real example instead of "Nicht erreichbar: <Liste>" -
    # nothing is unreachable in the test house right now.
    assert "07:00 Uhr" in preview and "zum Beispiel „Alle Geräte sind erreichbar.“" in preview, preview
    house.say("Ja.")
    [automation] = house.automations()
    states = {e.entity_id: e.state for e in house_entities()}
    states["light.stehlampe"] = "unavailable"
    [sent] = run(automation["actions"], World(states))
    assert sent.message == "Nicht erreichbar: Stehlampe"


@pytest.mark.parametrize(("digits", "limit"), [("²⁰", None), ("٢٠", 20), pytest.param("9" * 400, None, id="overflow")])
def test_battery_threshold_digits_for_queries_and_reports(digits, limit):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien unter {digits} Prozent liegen"
    answer = answer_health_query(f"Zeig {clause}", house_entities())
    report = parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.")

    if limit is None:
        assert answer is None and report is None
    else:
        assert answer is not None and answer.startswith(f"Unter {limit} %")
        assert report is not None and report.threshold == limit


def test_battery_query_reads_each_sensor_once(monkeypatch):
    from homeintent import device_health

    sensors = list(_batteries().values())
    sensors[0] = replace(sensors[0], state="NaN")
    calls = []
    read_percentage = device_health.battery_percentage

    def track_read(entity):
        calls.append(entity.entity_id)
        return read_percentage(entity)

    monkeypatch.setattr(device_health, "battery_percentage", track_read)
    answer = device_health.answer_health_query("Welche Batterien sind schwach?", sensors)

    assert answer is not None
    assert f"Keinen Wert melden: {sensors[0].friendly_name}." in answer
    assert calls == [sensor.entity_id for sensor in sensors]


@pytest.mark.parametrize("minus", ["-", "−"])
def test_negative_battery_threshold_keeps_its_sign(minus):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien unter {minus}10 Prozent liegen"
    answer = answer_health_query(f"Zeig {clause}", house_entities())
    report = parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.")

    assert answer is not None and answer.startswith("Keine Batterie liegt unter -10 %")
    assert report is not None and report.threshold == -10


@pytest.mark.parametrize("threshold", ["9,5", "9.5"])
def test_battery_threshold_uses_fractional_part_in_query_and_report(threshold):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien unter {threshold} Prozent liegen"
    answer = answer_health_query(f"Zeig {clause}", house_entities())
    report = parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.")

    assert answer is not None and answer.startswith("Unter 9,5 % liegt Batterie Rauchmelder oben (9 %)")
    assert report is not None and report.threshold == 9.5


@pytest.mark.parametrize(("threshold", "expected"), [
    ("20", "Unter 20 % liegt Türakku (19,99999 %)."),
    ("19,99999", "Keine Batterie liegt unter 19,99999 %; am niedrigsten ist Türakku mit 19,99999 %."),
])
def test_battery_query_preserves_reading_and_threshold_precision(threshold, expected):
    from homeintent.device_health import answer_health_query

    sensor = replace(next(iter(_batteries().values())), friendly_name="Türakku", state="19.99999")
    assert answer_health_query(f"Zeig welche Batterien unter {threshold} Prozent liegen", [sensor]) == expected


@pytest.mark.parametrize("thresholds", ["20 Prozent oder 30 Prozent", "30,5 % oder 20 Prozent", "20 oder 30 Prozent"])
def test_device_health_rejects_multiple_battery_thresholds(thresholds):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien unter {thresholds} liegen"
    assert answer_health_query(f"Zeig {clause}", house_entities()) is None
    assert parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.") is None


@pytest.mark.parametrize("threshold", ["15 Grad", "15 Volt"])
def test_device_health_requires_percent_for_explicit_battery_threshold(threshold):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien unter {threshold} liegen"
    assert answer_health_query(f"Zeig {clause}", house_entities()) is None
    assert parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.") is None


@pytest.mark.parametrize("unit", ["Prozent", "%"])
def test_device_health_understands_smaller_than_battery_threshold(unit):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien kleiner als 9,5 {unit} sind"
    answer = answer_health_query(f"Zeig {clause}", house_entities())
    report = parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.")

    assert answer == "Unter 9,5 % liegt Batterie Rauchmelder oben (9 %)."
    assert report is not None and report.threshold == 9.5


@pytest.mark.parametrize("threshold", ["dreißig Prozent", "abc %", "--5 Prozent", "-+5 %", "− 5 Prozent", "- 5 %"])
def test_device_health_does_not_replace_unparsed_threshold_with_default(threshold):
    from homeintent.device_health import answer_health_query, parse_health_report

    clause = f"welche Batterien unter {threshold} liegen"
    assert answer_health_query(f"Zeig {clause}", house_entities()) is None
    assert parse_health_report(f"Sag mir sonntags um 10 Uhr, {clause}.") is None


@pytest.mark.parametrize("schedule", ["jeden Sonntag", "jeden Sonntag um 10 Uhr"])
def test_battery_report_explains_absent_sensors_before_asking_for_schedule(monkeypatch, tmp_path, schedule):
    entities = [entity for entity in house_entities() if entity.device_class != "battery"]
    house = _house(monkeypatch, tmp_path, entities)

    turn = house.say(f"Sag mir {schedule}, welche Batterien unter 20 Prozent liegen.")

    assert "keinen freigegebenen Batteriesensor" in turn.speech
    assert "Um wie viel Uhr" not in turn.speech
    assert house.automations() == []


@pytest.mark.parametrize(("clock", "hour", "minute"), [
    ("7:30 Uhr", 7, 30),
    ("07:30 Uhr", 7, 30),
    ("sieben Uhr dreißig", 7, 30),
    ("sieben Uhr", 7, 0),
    ("7 Uhr abends", 19, 0),
    ("3 Uhr nachmittags", 15, 0),
    ("sieben Uhr abends", 19, 0),
])
def test_battery_report_accepts_spoken_clock_time(monkeypatch, tmp_path, clock, hour, minute):
    from homeintent.device_health import parse_health_report

    house = _house(monkeypatch, tmp_path)
    request = f"Sag mir sonntags um {clock}, welche Batterien unter 20 Prozent liegen."
    report = parse_health_report(request)
    assert report is not None
    assert (report.hour, report.minute) == (hour, minute)

    turn = house.say(request)

    assert f"{hour:02d}:{minute:02d} Uhr" in turn.speech
    assert offers_setup(turn.speech)
    assert house.automations() == []


@pytest.mark.parametrize("times", [
    "um 7 Uhr oder um 8 Uhr",
    "um 7 oder 8 Uhr",
    "um 7:30 und 8:30",
    "um acht Uhr dreißig oder um halb acht",
    "um sieben Uhr oder um 8 Uhr",
    "um sieben Uhr oder um acht Uhr",
])
def test_battery_report_does_not_choose_between_two_times(times):
    from homeintent.device_health import parse_health_report

    assert parse_health_report(
        f"Sag mir sonntags {times}, welche Batterien unter 20 Prozent liegen."
    ) is None


@pytest.mark.parametrize("days", [
    "montags oder freitags",
    "freitags oder montags",
    "jeden Montag oder Freitag",
    "jeden Freitag und Montag",
])
def test_battery_report_does_not_choose_between_recurrence_days(days):
    from homeintent.device_health import parse_health_report

    assert parse_health_report(
        f"Sag mir {days} um 10 Uhr, welche Batterien unter 20 Prozent liegen."
    ) is None


@pytest.mark.parametrize("clock", ["7:3 Uhr", "7:300 Uhr", "7.300 Uhr", "7,30 Uhr", "7,3 Uhr", "007:30 Uhr", "007.30 Uhr"])
def test_battery_report_does_not_truncate_invalid_clock_fields(clock):
    from homeintent.device_health import parse_health_report

    assert parse_health_report(
        f"Sag mir sonntags um {clock}, welche Batterien unter 20 Prozent liegen."
    ) is None
