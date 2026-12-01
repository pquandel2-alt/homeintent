"""Batteries and unreachable devices (7.9.2 B3).

Read-only questions are answered without "Ja":

* "Welche Batterien sind schwach?" - battery sensors (``device_class:
  battery``) below ``LOW_BATTERY_PERCENT``, lowest first;
* "Welche Geräte sind nicht erreichbar?" - released sensors and actors whose
  state is ``unavailable``.

Monitoring ("Melde dich, wenn ein Gerät nicht mehr erreichbar ist") is an
automation like every other one (preview and "Ja"): a state trigger to
``unavailable`` held for ``UNAVAILABLE_MIN_SECONDS``. Home Assistant
starts a ``for`` timer at every transition, also the ones at its own start,
so a restart can never cause a flood - only devices still unreachable the
minimum time after the restart are reported, each once.

Home-Assistant-free and deterministic; the language is constructions over
closed word classes, never sentences.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Sequence

from .entities import EntitySnapshot, normalize_for_compare
from .nlu.clock_language import normalize_clock_expressions

__all__ = (
    "DEVICE_DOMAINS",
    "BATTERY_WORDS",
    "LOW_BATTERY_PERCENT",
    "UNAVAILABLE_MIN_SECONDS",
    "answer_health_query",
    "battery_entities",
    "battery_percentage",
    "device_entities",
    "is_availability_event",
    "HealthReport",
    "parse_health_report",
    "report_message",
)

# "schwach" without a number: below this many percent (said in the answer).
LOW_BATTERY_PERCENT = 20
# "nicht mehr erreichbar": at least this long (said in the preview).
UNAVAILABLE_MIN_SECONDS = 600

# Released sensors and actors - what "ein Gerät" means. Helpers, scenes,
# scripts, people, notification and speech services are no devices.
DEVICE_DOMAINS = frozenset({
    "sensor", "binary_sensor", "light", "switch", "cover", "climate", "fan", "lock", "valve",
    "media_player", "vacuum", "lawn_mower", "humidifier", "water_heater", "alarm_control_panel",
    "camera", "assist_satellite",
})

BATTERY_WORDS = frozenset({"batterie", "batterien", "akku", "akkus", "batteriestand", "batteriestaende", "akkustand", "akkustaende"})
_LOW_WORDS = frozenset({"schwach", "schwache", "schwachen", "leer", "leere", "leeren", "niedrig", "niedrige",
                        "niedrigen", "aufladen", "wechseln", "tauschen", "erneuern", "knapp"})
_SCHEDULE_WORDS = frozenset({
    "jeden", "jede", "jedes", "taeglich", "woechentlich", "monatlich", "werktags", "wochentags",
    "montags", "dienstags", "mittwochs", "donnerstags", "freitags", "samstags", "sonntags", "immer",
    "wenn", "sobald", "falls",
})
_QUESTION_WORDS = frozenset({"welche", "welcher", "welches", "sind", "ist", "gibt", "wie", "wo", "muss", "muessen"})
_UNREACHABLE_PHRASES = (
    ("nicht", "erreichbar"), ("nicht", "verfuegbar"), ("unverfuegbar",), ("offline",), ("ausgefallen",),
    ("nicht", "verbunden"), ("keine", "verbindung"),
)


def _words(text: str) -> list[str]:
    folded = normalize_for_compare(text).replace("%", " prozent ")
    characters: list[str] = []
    for index, char in enumerate(folded):
        if char.isalnum():
            characters.append(char)
        elif (
            char in {"+", "-", "−"}
            and (index == 0 or not folded[index - 1].isalnum())
            and index + 1 < len(folded)
            and (
                folded[index + 1].isdigit()
                or folded[index + 1].isspace()
                or folded[index + 1] in {"+", "-", "−"}
            )
        ):
            characters.append("-" if char == "−" else char)
        elif (
            char in {",", "."}
            and 0 < index < len(folded) - 1
            and folded[index - 1].isdigit()
            and folded[index + 1].isdigit()
        ):
            characters.append(".")
        else:
            characters.append(" ")
    return "".join(characters).split()


def battery_entities(entities: Sequence[EntitySnapshot]) -> list[EntitySnapshot]:
    return [entity for entity in entities if entity.domain == "sensor" and entity.device_class == "battery"]


def device_entities(entities: Sequence[EntitySnapshot]) -> list[EntitySnapshot]:
    return [entity for entity in entities if entity.domain in DEVICE_DOMAINS]


def battery_percentage(entity: EntitySnapshot) -> float | None:
    try:
        value = float(str(entity.state).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return value if 0 <= value <= 100 else None


def format_battery_percentage(value: float) -> str:
    """Render a validated measurement without rounding it across a threshold."""
    return str(int(value)) if value == int(value) else str(value).replace(".", ",")


def _german_list(values: Sequence[str]) -> str:
    if len(values) <= 1:
        return "".join(values)
    return ", ".join(values[:-1]) + " und " + values[-1]


def has_multiple_battery_thresholds(text: str) -> bool:
    return len(re.findall(
        r"\d\s*(?:prozent\b|%|(?=(?:oder|und)\s+[−-]?\d+(?:[,.]\d+)?\s*(?:prozent\b|%)))",
        text, re.I,
    )) > 1


def _threshold(words: list[str]) -> float | None:
    """"unter 30 Prozent" in the question, else the default."""
    for index, word in enumerate(words[:-1]):
        if word in {"unter", "weniger"} or (word == "kleiner" and words[index + 1] == "als"):
            number_index = index + (2 if words[index + 1] == "als" else 1)
            follow = words[number_index] if number_index < len(words) else ""
            digits = follow[1:] if follow.startswith(("+", "-")) else follow
            if digits.replace(".", "").isdigit():
                if words[number_index + 1:number_index + 2] != ["prozent"]:
                    return None
                if digits.count(".") > 1 or not all(part.isdecimal() for part in digits.split(".")):
                    return None
                threshold = float(follow)
                return threshold if math.isfinite(threshold) else None
    if "prozent" in words and _has_limit(words):
        return None
    return float(LOW_BATTERY_PERCENT)


def _has_limit(words: list[str]) -> bool:
    return any(word in {"unter", "weniger"} for word in words) or any(
        (left, right) == ("kleiner", "als") for left, right in zip(words, words[1:])
    )


def _battery_answer(words: list[str], entities: Sequence[EntitySnapshot]) -> str | None:
    limit = _threshold(words)
    if limit is None:
        return None
    batteries = battery_entities(entities)
    if not batteries:
        return "Ich sehe keinen Batteriesensor. Batteriestände kann ich nur über freigegebene Batteriesensoren nennen."
    readable: list[tuple[EntitySnapshot, float]] = []
    unknown: list[str] = []
    for entity in batteries:
        value = battery_percentage(entity)
        if value is None:
            unknown.append(entity.friendly_name)
        else:
            readable.append((entity, value))
    low = sorted(((entity, value) for entity, value in readable if value < limit), key=lambda item: item[1])
    limit_text = f"{format_battery_percentage(limit)} %"
    if low:
        listed = _german_list([f"{entity.friendly_name} ({format_battery_percentage(value)} %)" for entity, value in low])
        head = f"Unter {limit_text} liegt {listed}." if len(low) == 1 else f"Unter {limit_text} liegen {listed}."
    elif readable:
        lowest, value = min(readable, key=lambda item: item[1])
        head = (
            f"Keine Batterie liegt unter {limit_text}; am niedrigsten ist {lowest.friendly_name} "
            f"mit {format_battery_percentage(value)} %."
        )
    else:
        head = "Keine Batterie meldet gerade einen Wert."
    if unknown:
        head += f" Keinen Wert melden: {_german_list(unknown)}."
    return head


def _unreachable_answer(entities: Sequence[EntitySnapshot]) -> str:
    devices = device_entities(entities)
    gone = sorted(entity.friendly_name for entity in devices if entity.state == "unavailable")
    if not gone:
        return f"Kein Gerät meldet „nicht verfügbar“: alle {len(devices)} freigegebenen Geräte sind erreichbar."
    verb = "ist" if len(gone) == 1 else "sind"
    return f"Nicht erreichbar {verb}: {_german_list(gone)}."


def answer_health_query(text: str, entities: Sequence[EntitySnapshot]) -> str | None:
    """The answer to a battery or reachability question, else ``None``."""
    words = _words(text)
    if not words or not (set(words) & (_QUESTION_WORDS | {"zeig", "zeige", "nenne", "liste"})):
        return None
    if set(words) & _SCHEDULE_WORDS or ("um" in words and "uhr" in words):
        # "Sag mir jeden Sonntag, welche Batterien …" is a report to set up,
        # never answered now (the schedule would be dropped).
        return None
    if set(words) & BATTERY_WORDS and (set(words) & _LOW_WORDS or _has_limit(words)):
        if has_multiple_battery_thresholds(text):
            return None
        return _battery_answer(words, entities)
    if any(
        all(part in words for part in phrase) for phrase in _UNREACHABLE_PHRASES
    ):
        return _unreachable_answer(entities)
    return None


# Predicates of an availability event ("… nicht mehr erreichbar ist",
# "… ausfällt", "… offline geht"), as normalized word sequences.
_AVAILABILITY_PREDICATES = (
    ("nicht", "mehr", "erreichbar"), ("nicht", "erreichbar"), ("nicht", "mehr", "verfuegbar"),
    ("nicht", "verfuegbar"), ("ausfaellt",), ("ausfallen",), ("ausgefallen",), ("offline",),
    ("nicht", "mehr", "antwortet"), ("keine", "verbindung"), ("die", "verbindung", "verliert"),
)


def is_availability_event(words: Sequence[str]) -> tuple[int, int] | None:
    """The span of an availability predicate in the event clause, if any."""
    keys = [normalize_for_compare(word.strip(",.;:!?")) for word in words]
    for phrase in _AVAILABILITY_PREDICATES:
        for start in range(len(keys) - len(phrase) + 1):
            if tuple(keys[start:start + len(phrase)]) == phrase:
                return start, start + len(phrase)
    return None



# --- scheduled reports ("Sag mir jeden Sonntag, welche Batterien …") -------

@dataclass(frozen=True)
class HealthReport:
    """A recurring report of weak batteries or unreachable devices."""

    kind: str  # "battery" | "unavailable"
    threshold: float
    weekdays: tuple[str, ...]  # () = every day
    hour: int | None
    minute: int = 0
    spoken_schedule: str = ""


_REPORT_VERBS = frozenset({
    "sag", "sage", "schick", "schicke", "melde", "meld", "gib", "berichte", "informiere", "zeig", "zeige",
    "nenne", "nenn", "benachrichtige",
})
_WEEKDAY_STEMS = {
    "montag": "mon", "dienstag": "tue", "mittwoch": "wed", "donnerstag": "thu", "freitag": "fri",
    "samstag": "sat", "sonntag": "sun",
}
_WORKDAYS = ("mon", "tue", "wed", "thu", "fri")
_CLOCK_RE = re.compile(
    r"\bum\s+(?P<hour>\d+)(?:(?P<separator>[:.,])(?P<minute>\d+))?\b(?![:.,]\d)(?:\s*uhr\b)?"
    r"(?:\s+(?P<alternative>(?:oder|und)\s+\d+(?:[:.,]\d+\b|\s*uhr\b)))?",
    re.IGNORECASE,
)


def _schedule(words: list[str]) -> tuple[tuple[str, ...], str] | None:
    schedules: set[tuple[tuple[str, ...], str]] = set()
    for index, word in enumerate(words):
        stem = word.removesuffix("s")
        previous = words[index - 1] if index else ""
        if stem in _WEEKDAY_STEMS and (word.endswith("s") or previous in {"jeden", "jedem"}):
            schedules.add(((_WEEKDAY_STEMS[stem],), f"jeden {stem.capitalize()}"))
            # "jeden Montag oder Freitag" shares the recurrence marker.
            following = words[index + 1:index + 3]
            if len(following) == 2 and following[0] in {"oder", "und"}:
                other_day = following[1].removesuffix("s")
                if other_day in _WEEKDAY_STEMS and other_day != stem:
                    return None
        elif word in {"werktags", "wochentags"} or (word in {"werktag", "wochentag"} and previous in {"jeden", "jedem"}):
            schedules.add((_WORKDAYS, "an Werktagen"))
        elif word == "taeglich" or (word in {"tag", "morgen", "abend"} and previous == "jeden"):
            schedules.add(((), "jeden Tag"))
    return next(iter(schedules)) if len(schedules) == 1 else None


def parse_health_report(text: str) -> HealthReport | None:
    """A report verb + a schedule + a battery/reachability question."""
    words = _words(text)
    if not words or not set(words) & _REPORT_VERBS:
        return None
    schedule = _schedule(words)
    if schedule is None:
        return None
    if set(words) & BATTERY_WORDS and (set(words) & _LOW_WORDS or _has_limit(words)):
        if has_multiple_battery_thresholds(text):
            return None
        kind = "battery"
    elif any(all(part in words for part in phrase) for phrase in _UNREACHABLE_PHRASES):
        kind = "unavailable"
    else:
        return None
    clocks = _CLOCK_RE.findall(normalize_clock_expressions(text, normalize_whole_hours=True))
    if len(clocks) > 1:
        return None
    hour_text, separator, minute_text, alternative = clocks[0] if clocks else ("", "", "", "")
    if alternative or separator == ",":
        return None
    if len(hour_text) > 2 or (minute_text and len(minute_text) != 2):
        return None
    hour = int(hour_text) if hour_text else None
    minute = int(minute_text or 0)
    if hour is not None and not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    threshold = _threshold(words)
    if threshold is None:
        return None
    return HealthReport(kind, threshold, schedule[0], hour, minute, schedule[1])


def report_message(report: HealthReport, entities: Sequence[EntitySnapshot]) -> tuple[str, str] | None:
    """(spoken form, Home Assistant template) of the report - the template is
    built from entity ids and registry names only, never from user text."""
    if report.kind == "battery":
        members = battery_entities(entities)
        if not members:
            return None
        threshold_literal = str(report.threshold)
        limit = threshold_literal.removesuffix(".0").replace(".", ",")
        missing = "Keine Batterie meldet gerade einen Wert."
        none_low = f"Keine Batterie liegt unter {limit} %."
        none_low_partial = f"Keine Batterie mit gültigem Messwert liegt unter {limit} %."
        missing_suffix = " ohne gültigen Messwert."
        names = json.dumps({entity.entity_id: entity.friendly_name for entity in members}, ensure_ascii=False)
        template = (
            "{% set ns = namespace(items=[], readable=false, missing=0) %}"
            "{% for entity, name in " + names + ".items() %}"
            "{% set value = states(entity) | replace(',', '.') | float(-1) %}"
            "{% if 0 <= value <= 100 %}"
            "{% set ns.readable = true %}"
            "{% if value < " + threshold_literal + " %}"
            "{% set spoken_value = (value | int) if value == (value | int) else (value | string | replace('.', ',')) %}"
            "{% set ns.items = ns.items + [(value, name ~ ' (' ~ spoken_value ~ ' %)')] %}"
            "{% endif %}{% else %}{% set ns.missing = ns.missing + 1 %}{% endif %}{% endfor %}"
            "{{ ('Batterien unter " + limit + " %: ' ~ ns.items | sort(attribute=0) "
            "| map(attribute=1) | join(', ')) if ns.items "
            "else '" + missing + "' if not ns.readable "
            "else '" + none_low_partial + "' if ns.missing else '" + none_low + "' }}"
            "{% if ns.readable and ns.missing %}"
            "{{ '. ' if ns.items else ' ' }}{{ ns.missing }} Batterie{{ 'n' if ns.missing > 1 else '' }}"
            + missing_suffix + "{% endif %}"
        )
        # The spoken form is what the report would say right now (7.9.3 A5).
        readable = False
        missing_count = 0
        low: list[tuple[float, str]] = []
        for entity in members:
            value = battery_percentage(entity)
            if value is None:
                missing_count += 1
                continue
            readable = True
            if value < report.threshold:
                spoken_value = format_battery_percentage(value)
                low.append((value, f"{entity.friendly_name} ({spoken_value} %)"))
        low.sort(key=lambda item: item[0])
        spoken = (
            f"Batterien unter {limit} %: " + ", ".join(label for _, label in low)
            if low else (none_low_partial if missing_count else none_low) if readable else missing
        )
        if readable and missing_count:
            separator = ". " if low else " "
            noun = "Batterien" if missing_count > 1 else "Batterie"
            spoken += f"{separator}{missing_count} {noun}{missing_suffix}"
        return spoken, template
    members = device_entities(entities)
    if not members:
        return None
    names = json.dumps({entity.entity_id: entity.friendly_name for entity in members}, ensure_ascii=False)
    template = (
        "{% set ns = namespace(items=[]) %}"
        "{% for entity, name in " + names + ".items() %}"
        "{% if states(entity) == 'unavailable' %}{% set ns.items = ns.items + [name] %}{% endif %}"
        "{% endfor %}"
        "{{ ('Nicht erreichbar: ' ~ ns.items | join(', ')) if ns.items else 'Alle Geräte sind erreichbar.' }}"
    )
    down = [entity.friendly_name for entity in members if entity.state == "unavailable"]
    return ("Nicht erreichbar: " + ", ".join(down) if down else "Alle Geräte sind erreichbar."), template
