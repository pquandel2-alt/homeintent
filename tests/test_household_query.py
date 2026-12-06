"""Read-only household questions are deterministic and never executable."""

from datetime import datetime, timezone

import pytest

from homeintent.entities import EntitySnapshot
from homeintent.household_query import match_household_query
from homeintent.nlu.language_frontend import analyse_language


NOW = datetime(2026, 8, 26, 14, 7, tzinfo=timezone.utc)
ENTITIES = [
    EntitySnapshot("person.philipp", "Philipp", "person", "home"),
    EntitySnapshot("person.anna", "Anna", "person", "not_home"),
    EntitySnapshot(
        "weather.home", "Wetter Zuhause", "weather", "partlycloudy",
        attributes={
            "temperature": 23.4,
            "humidity": 58,
            "forecast": [
                {"datetime": "2026-08-27T12:00:00+00:00", "condition": "sunny", "temperature": 25, "templow": 14}
            ],
        },
    ),
    EntitySnapshot(
        "sun.sun", "Sonne", "sun", "above_horizon",
        attributes={
            "next_rising": "2026-08-27T04:31:00+00:00",
            "next_setting": "2026-08-26T18:19:00+00:00",
        },
    ),
    EntitySnapshot("scene.filmabend", "Filmabend", "scene", "unknown"),
    EntitySnapshot("script.gute_nacht", "Gute Nacht", "script", "off"),
    EntitySnapshot(
        "media_player.tv", "Wohnzimmer Fernseher", "media_player", "idle",
        area_id="wohnzimmer", area_name="Wohnzimmer",
        attributes={"source_list": ["TV", "Netflix"]},
    ),
    EntitySnapshot(
        "climate.buero", "Heizung Büro", "climate", "heat",
        area_id="buero", area_name="Büro",
        attributes={"hvac_modes": ["heat", "auto"]},
    ),
    EntitySnapshot("sensor.remote_battery", "Fernbedienung Batterie", "sensor", "12", device_class="battery"),
    EntitySnapshot("sensor.phone_battery", "Handy Batterie", "sensor", "72", device_class="battery"),
]


@pytest.mark.parametrize(
    ("question", "expected"),
    (
        ("Wie spät ist es?", "14:07 Uhr"),
        ("Welches Datum haben wir?", "Mittwoch, der 26. August 2026"),
        ("Wer ist zuhause?", "Zuhause: Philipp"),
        ("Ist Anna zuhause?", "Anna ist laut Home Assistant nicht zuhause"),
        ("Wie ist das Wetter?", "teilweise bewölkt, 23,4 Grad"),
        ("Wie wird das Wetter morgen?", "Morgen wird es sonnig, bis 25 Grad"),
        ("Welche Batterien sind unter 20 Prozent?", "Fernbedienung Batterie mit 12 Prozent"),
        ("Gibt es Probleme im Haus?", "Schwache Batterien: Fernbedienung Batterie"),
        ("Wann geht die Sonne unter?", "heute um 18:19 Uhr unter"),
        ("Wann geht die Sonne auf?", "morgen um 04:31 Uhr auf"),
        ("Welche Szenen gibt es?", "Verfügbare Szenen: Filmabend"),
        ("Welche Skripte sind verfügbar?", "Verfügbare Skripte: Gute Nacht"),
        ("Welche Quellen hat der Fernseher im Wohnzimmer?", "TV, Netflix"),
        ("Welche Modi hat die Heizung im Büro?", "heat, auto"),
        ("Was kann der Fernseher im Wohnzimmer?", "Wiedergabe steuern"),
        ("Was kannst du?", "Automationen und Erinnerungen erstellen"),
    ),
)
def test_household_query_answers_from_snapshot_without_service_plan(question, expected):
    result = match_household_query(question, ENTITIES, NOW)

    assert result is not None, question
    assert result.plan is None
    assert expected in result.response_text


@pytest.mark.parametrize("question", [
    "Welche Batterien sind unter 20 Prozent?",
    "Gibt es Probleme im Haus?",
])
def test_household_battery_queries_skip_invalid_percentages(question):
    entities = [
        *ENTITIES,
        EntitySnapshot("sensor.invalid_battery", "Defekter Messwert", "sensor", "-1", device_class="battery"),
    ]

    result = match_household_query(question, entities, NOW)

    assert result is not None and result.plan is None
    assert "Fernbedienung Batterie" in result.response_text
    if question == "Gibt es Probleme im Haus?":
        assert result.response_text.endswith("Keine gültigen Batteriewerte: Defekter Messwert.")
    else:
        assert "Defekter Messwert" not in result.response_text


@pytest.mark.parametrize(
    "text",
    (
        "Schalte den Fernseher ein",
        "Vielleicht ist morgen schönes Wetter",
        "Erzähle mir einen Witz",
    ),
)
def test_household_query_does_not_claim_commands_or_unrelated_language(text):
    assert match_household_query(text, ENTITIES, NOW) is None


def test_shared_language_document_is_authoritative_for_query_routing():
    command_document = analyse_language("Schalte das Wohnzimmerlicht ein", ENTITIES)

    assert match_household_query(
        "Wie spät ist es?", ENTITIES, NOW, command_document
    ) is None


def test_explicit_outdoor_sensor_question_is_not_claimed_as_general_weather():
    entities = ENTITIES + [
        EntitySnapshot(
            "sensor.aussentemperatur_sensor_temperature",
            "Außentemperatur Sensor Temperatur",
            "sensor",
            "30.4",
            unit="°C",
            device_class="temperature",
        )
    ]

    result = match_household_query(
        "Welche Temperatur zeigt der Außentemperatur-Sensor?", entities, NOW
    )

    assert result is None


def test_appliance_completion_time_uses_exposed_timestamp_without_action():
    entities = ENTITIES + [
        EntitySnapshot(
            "sensor.waschmaschine_fertigstellungszeit",
            "Waschmaschine Fertigstellungszeit",
            "sensor",
            "2026-08-26T15:54:22+00:00",
            device_class="timestamp",
        )
    ]

    result = match_household_query("Wann ist die Waschmaschine fertig?", entities, NOW)

    assert result is not None
    assert result.plan is None
    assert result.is_query
    assert result.response_text == (
        "Laut Waschmaschine Fertigstellungszeit ist die Fertigstellung heute um 15:54 Uhr."
    )


def test_appliance_completion_time_never_first_matches_ambiguous_sensors():
    entities = ENTITIES + [
        EntitySnapshot(
            f"sensor.waschmaschine_{suffix}_fertigstellungszeit",
            f"Waschmaschine {name} Fertigstellungszeit",
            "sensor",
            "2026-08-26T15:54:22+00:00",
            device_class="timestamp",
        )
        for suffix, name in (("keller", "Keller"), ("bad", "Bad"))
    ]

    result = match_household_query("Wann ist die Waschmaschine fertig?", entities, NOW)

    assert result is not None
    assert result.plan is None
    assert result.response_text == "Welche Maschine meinst du? Ich habe nichts ausgeführt."


def test_appliance_completion_time_rejects_non_timestamp_sensor():
    entities = ENTITIES + [
        EntitySnapshot(
            "sensor.waschmaschine_fertigstellungszeit",
            "Waschmaschine Fertigstellungszeit",
            "sensor",
            "15:54",
        )
    ]

    result = match_household_query("Wann ist die Waschmaschine fertig?", entities, NOW)

    assert result is not None
    assert result.plan is None
    assert "keine eindeutig" in result.response_text


def test_problem_report_ignores_never_activated_scenes_but_keeps_unknown_devices():
    entities = [
        *ENTITIES,
        EntitySnapshot("switch.pumpe", "Pumpe", "switch", "unknown"),
        EntitySnapshot("button.klingel", "Klingel", "button", "unknown"),
        EntitySnapshot("scene.party", "Party", "scene", "unavailable"),
    ]

    result = match_household_query("Gibt es Probleme im Haus?", entities, NOW)

    assert result is not None
    assert result.plan is None
    text = result.response_text or ""
    assert "Nicht verfügbar: Pumpe, Party" in text
    assert "Filmabend" not in text
    assert "Klingel" not in text


@pytest.mark.parametrize(("limit", "expected"), [
    (100, "Keine Batterie mit gültigem Messwert liegt unter 100 Prozent. 1 Batterie ohne gültigen Messwert."),
    (120, "Unter 120 Prozent: Voller Akku mit 100 Prozent. 1 Batterie ohne gültigen Messwert."),
])
def test_household_battery_query_keeps_threshold_separate_from_valid_range(limit, expected):
    entities = [
        EntitySnapshot("sensor.full", "Voller Akku", "sensor", "100", device_class="battery"),
        EntitySnapshot("sensor.invalid", "Defekter Akku", "sensor", "101", device_class="battery"),
    ]

    result = match_household_query(f"Welche Batterien sind unter {limit} Prozent?", entities, NOW)

    assert result is not None and result.plan is None
    assert result.response_text == expected


@pytest.mark.parametrize(("threshold", "expected"), [
    ("²⁰", None),
    ("٢٠", "Unter 20 Prozent: Fernbedienung Batterie mit 12 Prozent."),
])
def test_household_battery_threshold_requires_decimal_digits(threshold, expected):
    result = match_household_query(f"Welche Batterien sind unter {threshold} Prozent?", ENTITIES, NOW)

    if expected is None:
        assert result is None
    else:
        assert result is not None and result.plan is None
        assert result.response_text == expected


@pytest.mark.parametrize("state", ["NaN", "101", "unavailable"])
def test_household_battery_query_reports_when_all_readings_are_invalid(state):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", state, device_class="battery")
    result = match_household_query("Welche Batterien sind unter 20 Prozent?", [sensor], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == "Keine der erfassten Batterien meldet gerade einen gültigen Wert."


@pytest.mark.parametrize("state", ["NaN", "101"])
def test_household_problem_overview_flags_invalid_battery_readings(state):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", state, device_class="battery")
    result = match_household_query("Gibt es Probleme im Haus?", [sensor], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == "Keine gültigen Batteriewerte: Türakku."


@pytest.mark.parametrize("minus", ["-", "−"])
def test_household_battery_query_preserves_negative_threshold(minus):
    sensor = EntitySnapshot("sensor.empty", "Leerer Akku", "sensor", "0", device_class="battery")
    result = match_household_query(f"Welche Batterien sind unter {minus}10 Prozent?", [sensor], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == "Keine bekannte Batterie liegt unter -10 Prozent."


@pytest.mark.parametrize("threshold", ["9,5", "9.5", "+9,5", "+9.5"])
def test_household_battery_query_preserves_fractional_threshold(threshold):
    below = EntitySnapshot("sensor.below", "Türakku", "sensor", "9", device_class="battery")
    equal = EntitySnapshot("sensor.equal", "Fensterakku", "sensor", "9.5", device_class="battery")
    question = f"Welche Batterien sind unter {threshold} Prozent?"

    for sensors in ([below, equal], [equal, below]):
        result = match_household_query(question, sensors, NOW)
        assert result is not None and result.plan is None
        assert result.response_text == "Unter 9,5 Prozent: Türakku mit 9 Prozent."


@pytest.mark.parametrize(("question", "expected"), [
    ("Welche Batterien sind unter 20 Prozent?", "Unter 20 Prozent: Türakku mit 19,99999 Prozent."),
    ("Gibt es Probleme im Haus?", "Schwache Batterien: Türakku (19,99999 Prozent)."),
])
@pytest.mark.parametrize("reading", ["19.99999", "19,99999"])
def test_household_battery_answers_preserve_fractional_readings(question, expected, reading):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", reading, device_class="battery")
    result = match_household_query(question, [sensor], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == expected


def test_household_problem_overview_prioritizes_lowest_batteries():
    sensors = [
        EntitySnapshot(f"sensor.battery_{level}", f"Akku {level}", "sensor", str(level), device_class="battery")
        for level in range(18, 9, -1)
    ]
    expected = "Schwache Batterien: " + ", ".join(
        f"Akku {level} ({level} Prozent)" for level in range(10, 18)
    ) + "."

    for ordered in (sensors, list(reversed(sensors))):
        result = match_household_query("Gibt es Probleme im Haus?", ordered, NOW)
        assert result is not None and result.plan is None
        assert result.response_text == expected


@pytest.mark.parametrize("question", [
    "Welche Batterien sind unter 20 Prozent?",
    "Gibt es schwache Batterien?",
])
def test_household_battery_query_reports_absent_sensors(question):
    temperature = EntitySnapshot("sensor.temperature", "Temperatur", "sensor", "12", device_class="temperature")
    result = match_household_query(question, [temperature], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == "Ich sehe keinen freigegebenen Batteriesensor."


@pytest.mark.parametrize("thresholds", ["20 Prozent oder 30 Prozent", "30,5 Prozent oder 20 %", "20 oder 30 Prozent"])
def test_household_battery_query_does_not_guess_between_two_thresholds(thresholds):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "10", device_class="battery")
    question = f"Welche Batterien sind unter {thresholds}?"

    result = match_household_query(question, [sensor], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == "Bitte nenne genau eine Prozentschwelle für die Batterien."


@pytest.mark.parametrize(("question", "expected"), [
    ("Gibt es schwache Batterien?", "Unter 20 Prozent: Türakku mit 19,5 Prozent."),
    ("Gibt es Probleme im Haus?", "Schwache Batterien: Türakku (19,5 Prozent)."),
])
def test_household_battery_answers_exclude_readings_at_default_threshold(question, expected):
    low = EntitySnapshot("sensor.low", "Türakku", "sensor", "19.5", device_class="battery")
    equal = EntitySnapshot("sensor.equal", "Fensterakku", "sensor", "20", device_class="battery")

    result = match_household_query(question, [equal, low], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == expected


@pytest.mark.parametrize("noun", ["Batterien", "Akkus", "Batteriestände", "Akkustände"])
def test_household_explicit_threshold_accepts_battery_synonyms(noun):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "25", device_class="battery")
    result = match_household_query(f"Welche {noun} sind unter 30 Prozent?", [sensor], NOW)

    assert result is not None and result.plan is None
    assert result.response_text == "Unter 30 Prozent: Türakku mit 25 Prozent."
