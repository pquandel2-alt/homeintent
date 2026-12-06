"""Compositional state-query tests without sentence-template enumeration."""

from __future__ import annotations

from itertools import permutations

import pytest

from homeintent.entities import EntitySnapshot
from homeintent.nlu.semantic_compiler import SemanticQueryCompiler
from homeintent.nlu.understanding import UnderstandingAuthority


WINDOWS = [
    EntitySnapshot(
        "binary_sensor.wohnzimmer", "Wohnzimmerfenster", "binary_sensor", "on",
        area_id="wohnzimmer", area_name="Wohnzimmer",
        floor_id="eg", floor_name="Erdgeschoss", floor_level=0,
        device_class="window",
    ),
    EntitySnapshot(
        "binary_sensor.kueche", "Küchenfenster", "binary_sensor", "off",
        area_id="kueche", area_name="Küche",
        floor_id="eg", floor_name="Erdgeschoss", floor_level=0,
        device_class="window",
    ),
    EntitySnapshot(
        "binary_sensor.buero", "Bürofenster", "binary_sensor", "on",
        area_id="buero", area_name="Büro",
        floor_id="dg", floor_name="Dachgeschoss", floor_level=1,
        device_class="window",
    ),
]


@pytest.mark.parametrize(
    "sentence",
    (
        "Sind im Erdgeschoss offene Fenster?",
        "Sind Fenster offen im Erdgeschoss?",
        "Im Erdgeschoss offene Fenster?",
        "Fenster offen Erdgeschoss?",
        "Offene Fenster, gibt es die im Erdgeschoss?",
        "Im Erdgeschoss, sind davon irgendwelche Fenster offen?",
    ),
)
def test_state_query_components_have_free_order(engine, sentence):
    result = engine.match(sentence, WINDOWS)

    assert result is not None
    assert result.plan is None
    assert [entity.entity_id for entity in result.command.entities] == [
        "binary_sensor.wohnzimmer"
    ]
    assert "Wohnzimmerfenster" in result.response_text or result.response_text.startswith("Ja")

    outcome = engine.understand(sentence, WINDOWS)
    assert outcome.authority is UnderstandingAuthority.V7_MIGRATED
    assert outcome.payload is not None
    assert outcome.payload.plan is None


@pytest.mark.parametrize(
    "sentence",
    (
        "Gibt es im Erdgeschoss noch ein offenes Fenster?",
        "Welche Fenster stehen im Erdgeschoss noch offen?",
        "Sind im Erdgeschoss offene Fenster vorhanden?",
        "Sag mir bitte, ob im Erdgeschoss Fenster offen sind",
    ),
)
def test_natural_state_query_shells_share_one_semantic_query_path(engine, sentence):
    result = engine.match(sentence, WINDOWS)

    assert result is not None
    assert result.plan is None
    assert [entity.entity_id for entity in result.command.entities] == [
        "binary_sensor.wohnzimmer"
    ]


def test_every_order_of_the_same_semantic_components_compiles(engine):
    """24 arrangements, one meaning; no arrangement-specific templates."""
    for parts in permutations(("Sind", "im Erdgeschoss", "offene", "Fenster")):
        result = engine.match(" ".join(parts) + "?", WINDOWS)

        assert result is not None, parts
        assert result.plan is None
        assert [entity.entity_id for entity in result.command.entities] == [
            "binary_sensor.wohnzimmer"
        ]


def test_closed_state_uses_same_composition_without_new_sentence_rule(engine):
    result = engine.match("Im Erdgeschoss: geschlossen, welche Fenster sind das?", WINDOWS)

    assert result is not None
    assert result.plan is None
    assert [entity.entity_id for entity in result.command.entities] == ["binary_sensor.kueche"]


def test_count_scope_is_composed_independently(engine):
    result = engine.match("Offene Fenster im ganzen Erdgeschoss, wie viele sind es?", WINDOWS)

    assert result is not None
    assert result.response_text == "1 Fenster ist geöffnet."


def test_no_matching_state_is_a_valid_answer(engine):
    result = engine.match("Gibt es im Dachgeschoss geschlossene Fenster?", WINDOWS)

    assert result is not None
    assert result.plan is None
    assert result.response_text == "Nein, es gibt keine Fenster."


@pytest.mark.parametrize(
    "sentence",
    (
        "Sind Fenster offen und geschlossen?",
        "Sind Fenster und Türen im Erdgeschoss offen?",
        "Fahre die Fenster im Erdgeschoss auf?",
    ),
)
def test_query_compiler_refuses_semantic_conflicts_and_commands(sentence):
    assert SemanticQueryCompiler.compile(sentence, WINDOWS) is None


def test_query_frame_marks_read_only_semantics(engine):
    result = engine.match("Sind im Erdgeschoss offene Fenster?", WINDOWS)

    assert result.frame.action.name == "QUERY"
    assert result.frame.quantity.kind.name == "ALL"


@pytest.mark.parametrize(
    ("sentence", "expected_ids"),
    (
        (
            "Welche Fenster sind im Erdgeschoss?",
            ["binary_sensor.wohnzimmer", "binary_sensor.kueche"],
        ),
        (
            "Im Erdgeschoss, welche Fenster gibt es dort?",
            ["binary_sensor.wohnzimmer", "binary_sensor.kueche"],
        ),
        ("Gibt es Fenster im Dachgeschoss?", ["binary_sensor.buero"]),
    ),
)
def test_stateless_plural_queries_use_the_same_composition(engine, sentence, expected_ids):
    result = engine.match(sentence, WINDOWS)

    assert result is not None
    assert result.plan is None
    assert {entity.entity_id for entity in result.command.entities} == set(expected_ids)


def test_every_bare_query_permutation_is_read_only(engine):
    for parts in permutations(("Welche", "Fenster", "im Erdgeschoss")):
        result = engine.match(" ".join(parts) + "?", WINDOWS)

        assert result is not None, parts
        assert result.plan is None
        assert {entity.entity_id for entity in result.command.entities} == {
            "binary_sensor.wohnzimmer",
            "binary_sensor.kueche",
        }


@pytest.mark.parametrize(
    "sentence",
    (
        "Welche Fenster sind in Küche und Büro offen?",
        "In Büro und Küche: welche offenen Fenster gibt es?",
        "Offene Fenster in der Küche und im Büro, wo sind sie?",
    ),
)
def test_coordinated_query_locations_are_one_read_only_union(engine, sentence):
    result = engine.match(sentence, WINDOWS)

    assert result is not None
    assert result.plan is None
    assert {entity.entity_id for entity in result.command.entities} == {
        "binary_sensor.buero",
    }
    assert len(result.frame.parameters["locations"]) == 2


def test_or_connected_locations_remain_ambiguous(engine):
    assert engine.match("Sind in Küche oder Büro Fenster offen?", WINDOWS) is None


@pytest.mark.parametrize(
    ("question", "valid", "invalid"),
    [
        ("Welche Batterien sind unter 20 Prozent?", "0", "-1"),
        ("Welche Batterien liegen über 90 Prozent?", "100", "101"),
        ("Welche Batterien liegen über 90 Prozent?", "95", "inf"),
    ],
)
def test_battery_comparison_only_matches_valid_percentages(engine, question, valid, invalid):
    valid_sensor = EntitySnapshot("sensor.valid_battery", "Türakku", "sensor", valid, device_class="battery")
    invalid_sensor = EntitySnapshot("sensor.invalid_battery", "Fensterakku", "sensor", invalid, device_class="battery")

    for sensors in ([valid_sensor, invalid_sensor], [invalid_sensor, valid_sensor]):
        result = SemanticQueryCompiler.compile(question, sensors)

        assert result is not None
        assert result.resolved_entities == [valid_sensor]

        answer = engine.match(question, sensors)
        assert answer is not None and answer.plan is None
        assert answer.command.entities == (valid_sensor,)


@pytest.mark.parametrize(("state", "expected"), [
    ("101", "Keine der erfassten Batterien meldet gerade einen gültigen Wert."),
    ("unavailable", "Keine der erfassten Batterien meldet gerade einen gültigen Wert."),
    ("75", "Gerade liegen keine Batterien über 90 Prozent."),
])
def test_battery_comparison_feedback_distinguishes_missing_readings(engine, state, expected):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", state, device_class="battery")
    question = "Welche Batterien liegen über 90 Prozent?"

    assert engine.match(question, [sensor]) is None
    assert engine.failure_feedback(question, [sensor]) == expected


def test_battery_comparison_rejects_an_overflowing_threshold(engine):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "75", device_class="battery")
    question = f"Welche Batterien liegen über {'9' * 400} Prozent?"

    assert SemanticQueryCompiler.compile(question, [sensor]) is None
    feedback = engine.failure_feedback(question, [sensor])
    assert feedback is not None
    assert "inf Prozent" not in feedback


@pytest.mark.parametrize(("missing_states", "expected"), [
    (["unavailable"], "1 Batterie ohne gültigen Messwert."),
    (["unavailable", "101"], "2 Batterien ohne gültigen Messwert."),
])
def test_battery_comparison_feedback_reports_partial_measurements(engine, monkeypatch, missing_states, expected):
    from homeintent.nlu import semantic_compiler

    valid = EntitySnapshot("sensor.valid", "Türakku", "sensor", "75", device_class="battery")
    missing = [
        EntitySnapshot(f"sensor.missing_{index}", f"Fensterakku {index}", "sensor", state, device_class="battery")
        for index, state in enumerate(missing_states)
    ]
    question = "Welche Batterien liegen über 90 Prozent?"
    calls = []
    read_percentage = semantic_compiler.battery_percentage

    def track_read(entity):
        calls.append(entity.entity_id)
        return read_percentage(entity)

    monkeypatch.setattr(semantic_compiler, "battery_percentage", track_read)

    for sensors in ([valid, *missing], [*missing, valid]):
        assert engine.match(question, sensors) is None
        calls.clear()
        assert engine.failure_feedback(question, sensors) == (
            "Gerade liegen keine Batterien mit gültigem Messwert über 90 Prozent. " + expected
        )
        assert sorted(calls) == sorted(sensor.entity_id for sensor in sensors)


@pytest.mark.parametrize("minus", ["-", "−"])
def test_semantic_battery_comparison_keeps_negative_threshold(engine, minus):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "0", device_class="battery")
    question = f"Welche Batterien liegen über {minus}10 Prozent?"

    result = SemanticQueryCompiler.compile(question, [sensor])

    assert result is not None
    assert result.resolved_entities == [sensor]
    assert result.frame.parameters["comparison"].value == -10
    answer = engine.match(question, [sensor])
    assert answer is not None and answer.plan is None
    assert answer.command.entities == (sensor,)


@pytest.mark.parametrize("threshold", ["19,99999", "19.99999"])
def test_empty_battery_comparison_preserves_fractional_threshold(engine, threshold):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "20", device_class="battery")
    question = f"Welche Batterien liegen über {threshold} Prozent?"
    assert engine.match(question, [sensor]) is not None

    question = f"Welche Batterien liegen unter {threshold} Prozent?"
    assert engine.failure_feedback(question, [sensor]) == (
        "Gerade liegen keine Batterien unter 19,99999 Prozent."
    )


def test_semantic_battery_comparison_lists_lowest_readings_first(engine):
    high = EntitySnapshot("sensor.a_tuerakku", "Türakku", "sensor", "10", device_class="battery")
    low = EntitySnapshot("sensor.z_fensterakku", "Fensterakku", "sensor", "9.5", device_class="battery")
    question = "Welche Batterien liegen unter 20 Prozent?"

    for sensors in ([high, low], [low, high]):
        result = SemanticQueryCompiler.compile(question, sensors)
        assert result is not None
        assert result.resolved_entities == [low, high]
        answer = engine.match(question, sensors)
        assert answer is not None
        assert answer.command.entities == (low, high)


def test_battery_comparison_feedback_reports_absent_sensors(engine):
    temperature = EntitySnapshot("sensor.temperature", "Temperatur", "sensor", "22", device_class="temperature")
    question = "Welche Batterien liegen über 90 Prozent?"

    assert engine.match(question, [temperature]) is None
    assert engine.failure_feedback(question, [temperature]) == "Ich sehe keinen freigegebenen Batteriesensor."


def test_battery_comparison_feedback_reports_absent_sensors_in_requested_room(engine):
    kitchen = EntitySnapshot("sensor.temperature", "Temperatur", "sensor", "22",
                             area_id="kueche", area_name="Küche", device_class="temperature")
    office = EntitySnapshot("sensor.battery", "Türakku", "sensor", "95",
                            area_id="buero", area_name="Büro", device_class="battery")
    sensors = [kitchen, office]
    question = "Welche Batterien in der Küche liegen über 90 Prozent?"

    assert engine.match(question, sensors) is None
    assert engine.failure_feedback(question, sensors) == "In der Küche sehe ich keinen freigegebenen Batteriesensor."
    assert engine.match("Welche Batterien im Büro liegen über 90 Prozent?", sensors) is not None


def test_battery_comparison_feedback_scopes_invalid_readings_to_requested_room(engine):
    kitchen = EntitySnapshot("sensor.kitchen", "Fensterakku", "sensor", "101",
                             area_id="kueche", area_name="Küche", device_class="battery")
    office = EntitySnapshot("sensor.office", "Türakku", "sensor", "95",
                            area_id="buero", area_name="Büro", device_class="battery")
    question = "Welche Batterien in der Küche liegen über 90 Prozent?"

    for sensors in ([kitchen, office], [office, kitchen]):
        assert engine.match(question, sensors) is None
        assert engine.failure_feedback(question, sensors) == (
            "In der Küche meldet gerade keine Batterie einen gültigen Wert."
        )


def test_battery_comparison_uses_percentage_after_numbered_room():
    sensor = EntitySnapshot(
        "sensor.battery", "Türakku", "sensor", "10",
        area_id="zimmer_2", area_name="Zimmer 2", device_class="battery",
    )

    result = SemanticQueryCompiler.compile("Welche Batterien in Zimmer 2 liegen unter 20 Prozent?", [sensor])

    assert result is not None
    assert result.frame.parameters["comparison"].value == 20
    assert result.resolved_entities == [sensor]


@pytest.mark.parametrize("thresholds", ["20 Prozent oder 30 Prozent", "30 % oder 20 %", "20 oder 30 Prozent"])
def test_battery_comparison_does_not_guess_between_two_thresholds(thresholds):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "10", device_class="battery")
    question = f"Welche Batterien liegen unter {thresholds}?"

    assert SemanticQueryCompiler.compile(question, [sensor]) is None


@pytest.mark.parametrize("threshold", ["1e-5", "20,5,5", "--5", "− 5", "- 5", "+ 5"])
def test_battery_comparison_does_not_read_suffix_of_invalid_threshold(threshold):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "0", device_class="battery")
    question = f"Welche Batterien liegen unter {threshold} Prozent?"

    assert SemanticQueryCompiler.compile(question, [sensor]) is None


@pytest.mark.parametrize("noun", ["Batterien", "Akkus", "Batteriestände", "Akkustände"])
def test_semantic_battery_comparison_recognizes_synonyms(noun):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "75", device_class="battery")
    result = SemanticQueryCompiler.compile(f"Welche {noun} liegen über 70 Prozent?", [sensor])

    assert result is not None
    assert result.resolved_entities == [sensor]


@pytest.mark.parametrize("thresholds", ["20 oder 30 Prozent", "30 % oder 20 %"])
def test_battery_comparison_feedback_asks_for_one_threshold(engine, thresholds):
    sensor = EntitySnapshot("sensor.battery", "Türakku", "sensor", "75", device_class="battery")
    question = f"Welche Akkus liegen über {thresholds}?"

    assert engine.match(question, [sensor]) is None
    assert engine.failure_feedback(question, [sensor]) == (
        "Bitte nenne genau eine Prozentschwelle für die Batterien."
    )
