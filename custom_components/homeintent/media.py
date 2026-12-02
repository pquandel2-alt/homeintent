"""Music and media (7.9.3 B3).

Commands: "Spiel Musik im Wohnzimmer", "Spiel Bayern 3 in der Küche",
"Pause", "Weiter", "Nächstes Lied", "Lauter", "Leiser", "Lautstärke 30",
"Mach die Musik aus".  Question: "Was läuft gerade?" (title and artist from
the attributes).

Target: a room in the sentence -> the media player there; a named player ->
that one; otherwise the player in the room of the voice satellite, else the
one that is playing.  Several candidates -> a question, never a guess.

Sources and stations only from ``source_list`` of the target (exact words,
case and umlauts folded).  "Musik" without a source plays the last used
source; without one HomeIntent asks.  The plan is executed like every
command (policy, ``service_executor``, confirmation tone, effect wait).

Home-Assistant-free and deterministic.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from .entities import EntitySnapshot, normalize_for_compare
from .media_semantics import MediaCapability, supports_media
from .nlu.device_ontology import entity_genera
from .nlu.place_model import PlaceKind
from .nlu.semantic_location import resolve_semantic_place
from .service_call import ServiceCallPlan

__all__ = (
    "QUEUE_MODES",
    "MediaRequest",
    "MediaPlayerResolution",
    "PendingMediaCommand",
    "claims_other_target",
    "MediaResolution",
    "now_playing",
    "is_named_play_request",
    "parse_media_request",
    "merge_media_continuation",
    "queue_directive_positions",
    "media_words",
    "MEDIA_CONTENT_WORDS",
    "MEDIA_LIGHT_VERBS",
    "MEDIA_OPERATION_WORDS",
    "PLAY_NAME_FILLERS",
    "PLAY_NAME_STOPS",
    "resolve_media",
    "resolve_media_player",
)

_PLAY_VERBS = frozenset({"spiel", "spiele", "spielen", "abspielen", "starte", "start", "leg", "lege", "mach", "mache"})
# Surface forms that can carry the same semantic PLAY operation.  They are
# building blocks, not complete sentence patterns: source, place and player
# are extracted independently below and still have to pass full coverage and
# exact target/library grounding before anything is executed.
_PLAY_SEMANTIC_ACTIONS = frozenset({
    "spiel", "spiele", "spielen", "abspielen", "starte", "start", "leg", "lege",
    "lass", "lasse", "laufen", "hoer", "hoere", "hoeren", "wechsel", "wechsle",
})
_PLAY_REQUEST_SHELL = frozenset({
    "ich", "du", "wir", "ihr", "kannst", "koenntest", "wuerdest", "magst",
    "moechte", "moechtest", "will", "willst", "haette", "sollst", "bitte",
    "gern", "gerne",
})
_MUSIC_WORDS = frozenset({"musik", "radio", "lied", "lieder", "song", "songs", "playlist", "sender", "titel"})
_PAUSE_WORDS = frozenset({"pause", "pausiere", "pausieren", "anhalten", "halt"})
_STOP_WORDS = frozenset({"stopp", "stop", "stoppe", "stoppen", "beende"})
_RESUME_WORDS = frozenset({"weiter", "fortsetzen", "fortfahren", "weiterspielen", "weitermachen"})
_NEXT_WORDS = frozenset({"naechstes", "naechster", "naechsten", "naechste", "ueberspringe", "ueberspring", "skip"})
_PREVIOUS_WORDS = frozenset({"vorheriges", "vorheriger", "vorherigen", "vorherige", "letztes", "letzten"})
_TRACK_WORDS = frozenset({"lied", "titel", "song", "track", "stueck"})
_LOUDER = frozenset({"lauter"})
_QUIETER = frozenset({"leiser"})
_VOLUME_WORDS = frozenset({"lautstaerke", "volume"})
_QUERY_WORDS = frozenset({"laeuft", "spielt", "singt", "hoere", "hoeren", "kommt"})
_POWER_ACTION_WORDS = frozenset({
    "mach", "mache", "schalte", "schalt", "stell", "stelle",
    "anmachen", "einschalten", "ausmachen", "ausschalten",
})
_MEDIA_DOMAIN = "media_player"
QUEUE_MODES = frozenset({"replace", "next", "add"})

# Generic light verbs that carry any media operation ("Mach …", "Stell …").
MEDIA_LIGHT_VERBS = frozenset({"mach", "mache", "schalte", "schalt", "stell", "stelle", "dreh", "drehe"})
# Words that stop the free-text name of a play command (the place or player).
PLAY_NAME_STOPS = frozenset({"im", "in", "am", "auf", "ueber"})
# Words the play reader drops from the free-text name.
PLAY_NAME_FILLERS = frozenset({
    "bitte", "mal", "eben", "doch", "etwas", "an", "ab", "ein",
    "mein", "meine", "meinen", "meiner", "gespeichert", "gespeicherte",
    "gespeicherten", "favorit", "favoriten", "favorisierte", "favorisierten",
})
# The closed lexemes each media operation consists of.  The parser selects
# the operation from them; the complete-coverage check (``media_coverage``)
# accepts exactly these words for the selected operation, so a lexeme of a
# different operation in the same sentence stays an unexplained residue.
MEDIA_OPERATION_WORDS: dict[str, frozenset[str]] = {
    "play": (
        _PLAY_VERBS | _PLAY_SEMANTIC_ACTIONS | _PLAY_REQUEST_SHELL
        | PLAY_NAME_FILLERS | frozenset({"was", "auf", "zu"})
    ),
    "pause": _PAUSE_WORDS | frozenset({"pause"}),
    "stop": _STOP_WORDS,
    "resume": _RESUME_WORDS | frozenset({"mit", "spiel", "spiele"}),
    "next": _NEXT_WORDS | _TRACK_WORDS | frozenset({"ueberspringe", "ueberspring", "skip", "spiel", "spiele"}),
    "previous": _PREVIOUS_WORDS | _TRACK_WORDS | frozenset({"spiel", "spiele"}),
    "louder": _LOUDER,
    "quieter": _QUIETER,
    "volume": _VOLUME_WORDS | frozenset({"auf", "prozent", "setze", "setz"}),
    "mute": frozenset({"stumm", "stummschalten"}),
    "unmute": frozenset({"ton", "an", "laut"}),
    "off": frozenset({"aus", "stopp", "stop", "ausmachen", "ausschalten"}),
    "on": frozenset({"an", "ein", "anmachen", "einschalten", "starte", "start"}),
}
MEDIA_CONTENT_WORDS = _MUSIC_WORDS | frozenset({"wiedergabe", "ton"})


@dataclass(frozen=True)
class MediaRequest:
    op: str  # play | pause | resume | next | previous | louder | quieter | volume | off | query
    source_words: tuple[str, ...] = ()  # "Bayern 3" for play
    volume: int | None = None  # percent for "volume"
    text: str = ""
    media_type: str | None = None
    library_only: bool = False
    enqueue: str = "replace"
    # Fields explicitly stated in this utterance.  In particular, the
    # default ``replace`` is not an instruction to overwrite a pending mode.
    explicit_fields: frozenset[str] = frozenset()
    # Canonical word positions occupied by the free-text source in the
    # original utterance.  This lets complete coverage prove source binding
    # for different German word orders without re-guessing it.  Manually
    # constructed/legacy requests leave it empty and use the exact fallback.
    source_positions: frozenset[int] = frozenset()


_TYPE_MARKERS = {
    "artist": frozenset({"kuenstler", "kuenstlerin", "interpret", "interpretin"}),
    "album": frozenset({"album", "alben"}),
    "playlist": frozenset({"playlist", "playliste", "wiedergabeliste"}),
    "track": frozenset({"titel", "song", "track", "stueck", "lied"}),
    "radio": frozenset({"sender", "radiosender", "radiostation", "station"}),
}
_LIBRARY_MARKERS = frozenset({
    "mein", "meine", "meinen", "meiner", "gespeichert", "gespeicherte", "gespeicherten",
    "favorit", "favoriten", "favorisierte", "favorisierten",
})


def _words(text: str) -> list[str]:
    folded = normalize_for_compare(text)
    return "".join(char if char.isalnum() else " " for char in folded).split()


def _is_resume_surface(word: str) -> bool:
    """Recognise inflected separable resume verbs as an operation.

    German inserts ``zu`` inside separable verbs (``weiterzuspielen``), so a
    plain closed-token lookup would mistake that infinitive for a library
    title.  Stems keep the distinction morphological rather than tying it to
    one polite sentence shell.
    """

    return word in _RESUME_WORDS or word.startswith(
        ("weiterspiel", "weiterzuspiel", "fortsetz", "fortzusetz", "fortfahr", "fortzufahr")
    )


def media_words(text: str) -> list[str]:
    """The folded word sequence every media reading works on."""
    return _words(text)


def _short(words: list[str], allowed: frozenset[str], extra: frozenset[str] = frozenset()) -> bool:
    """A short command made only of these words, music words, room phrases and fillers."""
    fillers = frozenset({"bitte", "mal", "die", "den", "das", "der", "im", "in", "auf", "am", "dem", "noch", "etwas",
                         "ein", "bisschen", "jetzt", "doch", "musik", "radio", "wieder", "es", "wiedergabe",
                         "dort", "da", "hier", "ton"})
    # No word-count limit: ``media_coverage`` proves the complete sentence.
    if not set(words) & allowed:
        return False
    # Before a room phrase ("… im Wohnzimmer") only command words and fillers.
    cut = next((index for index, word in enumerate(words) if word in {"im", "in", "am", "auf"}), len(words))
    return all(word in allowed | extra | fillers | _MUSIC_WORDS for word in words[:cut])


def _has_media_power_form(words: Sequence[str], present: set[str]) -> bool:
    """An action lexeme or a bounded verbless media request, never a query."""
    if present & _POWER_ACTION_WORDS:
        return True
    return bool(words) and words[0] in {"musik", "radio", "bitte"} and not (
        present & {"ist", "sind", "war", "waren", "welche", "welcher", "welches"}
    )


def queue_directive_positions(words: Sequence[str]) -> tuple[frozenset[int], str]:
    """Word positions of one explicit queue modifier and its closed value.

    The remaining words continue through the ordinary type/name/player
    composition, so a queue modifier can never become part of a library search
    term.  Continuations need not repeat a play verb.  The positions are also
    what the complete-coverage check (``media_coverage``) counts as consumed by
    the queue directive.
    """
    if not words:
        return frozenset(), "replace"
    for index in range(len(words) - 1):
        if words[index] == "als" and words[index + 1] == "naechstes":
            return frozenset({index, index + 1}), "next"
    queue_words = {"warteschlange", "queue"}
    present = set(words)
    for queue_index, word in enumerate(words):
        if word not in queue_words:
            continue
        hinzu_index = next(
            (
                index
                for index in range(
                    queue_index + 1, min(len(words), queue_index + 3)
                )
                if words[index] == "hinzu"
            ),
            None,
        )
        danach_index = next(
            (
                index
                for index in range(max(0, queue_index - 3), queue_index)
                if words[index] == "danach"
            ),
            None,
        )
        if hinzu_index is None and danach_index is None:
            continue
        start = queue_index
        add_verb_index = None
        if danach_index is not None:
            start = danach_index
        else:
            while start > 0 and words[start - 1] in {
                "in", "die", "der", "den", "zur"
            }:
                start -= 1
            add_verb_index = next(
                (
                    index
                    for index in range(max(0, start - 4), start)
                    if words[index] in {"fuege", "fueg", "fuegen"}
                ),
                None,
            )
        end = hinzu_index if hinzu_index is not None else queue_index
        removed = set(range(start, end + 1))
        joiner_index = start - 1
        if add_verb_index is not None:
            removed.add(add_verb_index)
            joiner_index = add_verb_index - 1
        if joiner_index >= 0 and words[joiner_index] == "und":
            removed.add(joiner_index)
        return frozenset(removed), "add"
    replace_at = next(
        (index for index, word in enumerate(words) if word.startswith("ersetz")), None
    )
    if present & queue_words and replace_at is not None:
        removed = {replace_at} | {
            index for index, word in enumerate(words) if word in queue_words
        }
        # Only the joiner directly before and the article directly after the
        # directive belong to it ("… und ersetze die Warteschlange").
        if replace_at > 0 and words[replace_at - 1] == "und":
            removed.add(replace_at - 1)
        if replace_at + 1 < len(words) and words[replace_at + 1] == "die":
            removed.add(replace_at + 1)
        return frozenset(removed), "replace"
    return frozenset(), "replace"


def _queue_directive(words: list[str]) -> tuple[list[str], str]:
    """Remove one explicit queue modifier and return its closed value."""
    removed, mode = queue_directive_positions(words)
    return [word for index, word in enumerate(words) if index not in removed], mode


_PLAY_SOURCE_FILLERS = frozenset({
    "bitte", "mal", "eben", "doch", "etwas", "jetzt", "kurz", "schnell",
    "mir", "uns", "dort", "da", "hier", "gern", "gerne",
})
_MEDIA_TARGET_GENERA = frozenset({"media", "tv"})


def _overlapping_word_positions(tokens: Sequence[object], start: int, end: int) -> set[int]:
    return {
        index for index, token in enumerate(tokens)
        if int(getattr(token, "start")) < end and start < int(getattr(token, "end"))
    }


def _parse_play_request(
    text: str,
    raw_words: list[str],
    queue_positions: frozenset[int],
    enqueue: str,
    entities: Sequence[EntitySnapshot],
) -> MediaRequest | None:
    """Compose PLAY from independent action, source and target evidence.

    This is intentionally not a list of sentence templates.  It identifies a
    bounded German play action, removes registry-grounded player/place spans,
    and leaves the remaining phrase as the exact Music Assistant/source name.
    The positions are carried into ``media_coverage`` so unknown tails cannot
    disappear between understanding and execution.
    """

    from .nlu.coordination import opens_clause
    from .nlu.language_frontend import tokenize_language
    from .nlu.self_correction import utterance_fields

    all_tokens = list(tokenize_language(text))
    tokens = [
        token for token in all_tokens
        if token.is_word or token.is_number
    ]
    words = [token.canonical for token in tokens]
    if words != raw_words:
        return None
    present = {
        word for index, word in enumerate(words) if index not in queue_positions
    }
    # Transport/volume lexemes own their established operations.  A generic
    # light verb plus ``Musik`` must never turn ``Mach die Musik lauter`` into
    # a request to search for a source named "Musik lauter".
    if any(_is_resume_surface(word) for word in present) or present & (
        _PAUSE_WORDS | _STOP_WORDS | _NEXT_WORDS
        | _PREVIOUS_WORDS | _LOUDER | _QUIETER | _VOLUME_WORDS
        | frozenset({"stumm", "stummschalten"})
    ):
        return None
    if present & {"dreh", "drehe"} and present & {
        "hoch", "rauf", "runter", "herunter",
    }:
        # Colloquial separable volume verbs belong to the established device
        # operation (``dreh das Radio runter``), not to a source called
        # ``Radio runter``.
        return None
    action_positions = {
        index for index, word in enumerate(words)
        if word in _PLAY_SEMANTIC_ACTIONS
    }
    shell_positions = {
        index for index, word in enumerate(words)
        if word in _PLAY_REQUEST_SHELL
    }

    leading = next(
        (word for index, word in enumerate(words) if index not in shell_positions),
        "",
    )
    if leading in {"lass", "lasse", "lassen"} and not (
        present & {"laufen", "spielen", "abspielen"}
    ):
        return None
    direct_action = bool(action_positions) and (
        leading in _PLAY_SEMANTIC_ACTIONS
        or bool(present & _PLAY_REQUEST_SHELL)
        or {"lass", "lasse"} & present and "laufen" in present
    )
    light_action = words[:1] and words[0] in MEDIA_LIGHT_VERBS and bool(
        present & {"musik", "radio", "sender", "radiosender", "radiostation", "station"}
    )
    # A verbless polite request can still name a player before the source
    # (``Auf dem Studiolautsprecher bitte WDR zwei``).  Only those locative or
    # media-typed shapes need registry grounding.  Ordinary device commands
    # with generic light verbs return here before scanning thousands of
    # entities.
    polite_candidate = "bitte" in present and bool(
        present & (
            PLAY_NAME_STOPS
            | {"radio", "sender", "radiosender", "radiostation", "station"}
        )
    )
    if not (direct_action or light_action or polite_candidate):
        return None

    fields, _rest = utterance_fields(text, entities)
    grounded_positions: set[int] = set()
    explicit_media_target = False
    for item in fields:
        positions = _overlapping_word_positions(tokens, item.start, item.end)
        if item.kind == "place":
            grounded_positions.update(positions)
            continue
        if item.kind != "target":
            continue
        registry_ids = item.registry_ids
        genera = set(item.genera)
        registry_media = bool(registry_ids) and all(
            entity_id.startswith("media_player.") for entity_id in registry_ids
        )
        # A media device noun after a target preposition is a target.  A
        # leading ``Radio`` in ``Radio Energy`` remains part of the source so
        # exact library grounding can decide whether that is its real name.
        first = min(positions, default=-1)
        # An explicit station marker makes a following registry namesake
        # part of the source. A target preposition still binds the device.
        radio_source = False
        if registry_media and first > 1 and words[first - 1] == "radio":
            before_radio = first - 2
            if words[before_radio] == "das":
                before_radio -= 1
            while before_radio >= 0 and words[before_radio] in _PLAY_SOURCE_FILLERS:
                before_radio -= 1
            radio_source = before_radio in action_positions
        if registry_media and first > 0 and (words[first - 1] in _TYPE_MARKERS["radio"] or radio_source):
            continue
        preceded_by_target_preposition = (
            first > 0 and words[first - 1] in PLAY_NAME_STOPS
        )
        genus_media = bool(genera & _MEDIA_TARGET_GENERA) or (
            "radio" in genera and preceded_by_target_preposition
        )
        if registry_media or genus_media:
            grounded_positions.update(positions)
            first_position = min(positions, default=-1)
            if first_position > 0 and words[first_position - 1] in PLAY_NAME_STOPS:
                grounded_positions.add(first_position - 1)
            explicit_media_target = explicit_media_target or registry_media

    if leading in {"starte", "start"} and not (
        present & MEDIA_CONTENT_WORDS or explicit_media_target
    ):
        direct_action = False
    polite_ellipsis = "bitte" in present and (
        explicit_media_target
        or bool(present & {"radio", "sender", "radiosender", "radiostation", "station"})
    )
    if not (direct_action or light_action or polite_ellipsis):
        return None

    excluded = set(queue_positions) | grounded_positions | action_positions | shell_positions
    if light_action:
        excluded.update(
            index for index, word in enumerate(words) if word in MEDIA_LIGHT_VERBS
        )
    excluded.update(
        index for index, word in enumerate(words)
        if word in _PLAY_SOURCE_FILLERS
    )
    # Separable particles and ``wechsel auf`` describe the operation.  Other
    # unresolved locatives stop the source phrase and remain visible residue
    # in complete coverage (for example ``im unbekannten Raum``).
    blocked: set[int] = set()
    source_before_grounding = bool(grounded_positions) and any(
        index < min(grounded_positions)
        and index not in excluded
        and words[index] not in PLAY_NAME_STOPS
        for index in range(len(words))
    )
    clause_joiners = {
        "und", "oder", "dann", "danach", "anschliessend", "ausserdem",
        "sowie", "zudem", "aber", "sondern", "bevor", "nachdem", "waehrend",
    }
    for index, token in enumerate(tokens):
        if index in queue_positions or token.canonical not in clause_joiners:
            continue
        token_index = next(
            position for position, candidate in enumerate(all_tokens)
            if candidate.start == token.start and candidate.end == token.end
        )
        if opens_clause(all_tokens, token_index) or (
            source_before_grounding and index > max(grounded_positions)
        ):
            blocked.update(range(index, len(words)))
            break
    for index, word in enumerate(words):
        if index in grounded_positions or word not in PLAY_NAME_STOPS:
            continue
        if index > 0 and words[index - 1] in {"wechsel", "wechsle"}:
            excluded.add(index)
            continue
        blocked.update(range(index, len(words)))
        break
    excluded.update(
        index for index, word in enumerate(words)
        if word in {"an", "ein", "ab", "zu"}
        and (index == len(words) - 1 or index in action_positions or light_action)
    )

    source_candidates = {
        index: word for index, word in enumerate(words)
        if index not in excluded and index not in blocked
    }
    source_vocabulary = set(source_candidates.values())
    marked_types = [
        kind for kind, markers in _TYPE_MARKERS.items()
        if source_vocabulary & markers
    ]
    media_type = marked_types[0] if len(marked_types) == 1 else None
    marker_words = _TYPE_MARKERS[media_type] if media_type is not None else frozenset()
    library_only = bool(source_vocabulary & _LIBRARY_MARKERS)
    for index, word in source_candidates.items():
        if word in marker_words or word in _LIBRARY_MARKERS:
            excluded.add(index)
            if index > 0 and words[index - 1] in {"der", "die", "das", "den", "dem"}:
                excluded.add(index - 1)

    source_positions = frozenset(
        index for index in range(len(words))
        if index not in excluded and index not in blocked
    )
    named = tuple(words[index] for index in sorted(source_positions))
    source_order = sorted(source_positions)
    if (
        len(source_order) >= 2
        and words[source_order[0]] in {"der", "die", "das", "den", "dem"}
        and words[source_order[1]] in _MUSIC_WORDS
    ):
        source_positions = frozenset(source_order[1:])
        named = tuple(words[index] for index in source_order[1:])
    if {"lass", "lasse", "lassen"} & present and set(named) <= {
        "an", "aus", "offen", "zu", "laufen", "brennen",
    }:
        return None
    if set(named) <= MEDIA_CONTENT_WORDS | {"etwas", "was", "ein", "bisschen"}:
        named = ()
        source_positions = frozenset()
    if not named and not (
        present & (MEDIA_CONTENT_WORDS | {"was", "etwas", "bisschen"})
    ):
        return None

    explicit: set[str] = set()
    if named:
        explicit.add("source_words")
    if media_type is not None:
        explicit.add("media_type")
    if library_only:
        explicit.add("library_only")
    if queue_positions:
        explicit.add("enqueue")
    return MediaRequest(
        "play",
        named,
        text=text,
        media_type=media_type,
        library_only=library_only,
        enqueue=enqueue,
        explicit_fields=frozenset(explicit),
        source_positions=source_positions,
    )


def parse_media_request(
    text: str, entities: Sequence[EntitySnapshot] = ()
) -> MediaRequest | None:
    """A media command or "Was läuft?", else ``None``."""
    raw_words = _words(text)
    queue_positions, enqueue = queue_directive_positions(raw_words)
    words = [
        word for index, word in enumerate(raw_words)
        if index not in queue_positions
    ]
    present = set(words)
    if not words or present & {"wenn", "sobald", "falls", "nicht", "kein", "keine"}:
        return None
    if present & {"alle", "allen", "saemtliche", "saemtlichen"}:
        return None  # "Pausiere alle Medien": the multi-target plan with its preview
    if words[0] in {"was", "welches", "welcher", "wer"} and present & _QUERY_WORDS and (
        present & {"gerade", "jetzt", "da", "lied", "titel", "song", "radio", "musik", "im", "in", "auf", "am"}
        or len(words) <= 3
    ):
        return MediaRequest("query", text=text)
    if present & _NEXT_WORDS and present & _TRACK_WORDS or (words[0] in {"ueberspringe", "ueberspring", "skip"}):
        return MediaRequest("next", text=text)
    if present & _PREVIOUS_WORDS and present & _TRACK_WORDS:
        return MediaRequest("previous", text=text)
    if present & _LOUDER and _short(words, _LOUDER, frozenset({"mach", "mache", "stell", "stelle", "dreh", "drehe"})):
        return MediaRequest("louder", text=text)
    if present & _QUIETER and _short(words, _QUIETER, frozenset({"mach", "mache", "stell", "stelle", "dreh", "drehe"})):
        return MediaRequest("quieter", text=text)
    if present & _VOLUME_WORDS:
        numbers = [int(word) for word in words if word.isdigit()]
        if len(numbers) == 1 and 0 <= numbers[0] <= 100:
            return MediaRequest("volume", volume=numbers[0], text=text)
        return None
    # A bare "Stopp" remains the universal conversation cancellation.  An
    # explicitly named playback is the standard media_player.media_stop.
    if words[0] in _STOP_WORDS and present & {"musik", "radio", "wiedergabe", "lied", "titel"}:
        return MediaRequest("stop", text=text)
    if present & {"stumm", "stummschalten"} and present & {"musik", "radio", "ton", "wiedergabe"}:
        return MediaRequest("mute", text=text)
    if words[0] in {"mach", "mache", "schalte", "schalt"} and "ton" in present and (
        "an" in present or "laut" in present
    ):
        return MediaRequest("unmute", text=text)
    # A bare "Stopp"/"Halt" stays the universal cancel; "Pause" pauses.
    if words[0] in _PAUSE_WORDS and (
        words == ["pause"] or words[0] in {"pausiere", "pausieren"}
        or present & _MUSIC_WORDS or present & {"im", "in", "am", "auf"}
    ):
        return MediaRequest("pause", text=text)
    if words[0] in {"mach", "mache"} and "pause" in present and _short(
        words, frozenset({"pause"}), frozenset({"mach", "mache"})
    ):
        return MediaRequest("pause", text=text)
    if words[0] in {"mach", "mache"} and "weiter" in present and _short(
        words, frozenset({"weiter"}), frozenset({"mach", "mache", "mit"})
    ):
        return MediaRequest("resume", text=text)
    if (
        present & {"musik", "radio"}
        and (present & {"aus", "stopp", "stop", "ausmachen", "ausschalten"})
        and _has_media_power_form(words, present)
    ):
        return MediaRequest("off", text=text)
    play_request = _parse_play_request(
        text, raw_words, queue_positions, enqueue, entities
    )
    # A named medium makes ``Mach Radio Energy an`` a PLAY request.  A bare
    # ``Mach das Radio an`` still reaches the established power/resume path.
    if (
        play_request is not None
        and play_request.source_words
        and not set(play_request.source_words) <= _RESUME_WORDS
    ):
        return play_request
    if present & {"musik", "radio"} and (
        present & {"an", "ein", "anmachen", "einschalten"}
    ) and (
        _has_media_power_form(words, present)
    ):
        return MediaRequest("on", text=text)
    if words[0] in _RESUME_WORDS and (len(words) == 1 or present & _MUSIC_WORDS or present & {
        "im", "in", "am", "auf", "spielen"
    }):
        return MediaRequest("resume", text=text)
    if words[0] in {"spiel", "spiele"} and present & _RESUME_WORDS and _short(
        words, _RESUME_WORDS, frozenset({"spiel", "spiele"})
    ):
        return MediaRequest("resume", text=text)
    if play_request is not None:
        return play_request
    return None


def is_named_play_request(
    text: str, entities: Sequence[EntitySnapshot]
) -> bool:
    """Whether a maintain-looking surface actually binds a named PLAY."""

    request = parse_media_request(text, entities)
    return bool(
        request is not None and request.op == "play" and request.source_words
    )


_CONTINUATION_PRONOUNS = frozenset({"es", "das", "dort", "da", "hier"})


def merge_media_continuation(
    pending: MediaRequest, text: str, entities: Sequence[EntitySnapshot] = ()
) -> MediaRequest | None:
    """Merge one bounded amendment into an open typed media request.

    The parser's default values never overwrite inherited fields.  Only
    fields recorded as explicit in the new turn are applied.
    """

    words = _words(text)
    queue_positions, queue_mode = queue_directive_positions(words)
    fresh = parse_media_request(text, entities)
    if fresh is not None and fresh.op != pending.op:
        return None

    source_request = pending
    media_type = pending.media_type
    library_only = pending.library_only
    explicit = set(pending.explicit_fields)
    if fresh is not None:
        if (
            "source_words" in fresh.explicit_fields
            and fresh.source_words
            and not set(fresh.source_words) <= _CONTINUATION_PRONOUNS
        ):
            source_request = fresh
            explicit.add("source_words")
        if "media_type" in fresh.explicit_fields:
            media_type = fresh.media_type
            explicit.add("media_type")
        if "library_only" in fresh.explicit_fields:
            library_only = fresh.library_only
            explicit.add("library_only")
    enqueue = pending.enqueue
    if queue_positions:
        enqueue = queue_mode
        explicit.add("enqueue")

    source_words = source_request.source_words
    source_positions = frozenset()
    if pending.op == "play" and source_words:
        source_name = media_source_as_said(source_request)
        merged_text = f"Spiel {source_name} {text}".strip()
        source_positions = frozenset(range(1, len(source_words) + 1))
    else:
        merged_text = text
    return MediaRequest(
        pending.op,
        source_words,
        pending.volume,
        merged_text,
        media_type,
        library_only,
        enqueue,
        frozenset(explicit),
        source_positions=source_positions,
    )


@dataclass(frozen=True)
class MediaResolution:
    plan: ServiceCallPlan | None
    spoken: str  # the success text, or the honest answer / question
    question: bool = False


@dataclass(frozen=True)
class MediaPlayerResolution:
    player: EntitySnapshot | None
    spoken: str = ""
    question: bool = False
    candidates: tuple[EntitySnapshot, ...] = ()


@dataclass(frozen=True)
class PendingMediaCommand:
    """A typed missing-player continuation stored by the dialog manager."""

    request: MediaRequest
    player_ids: tuple[str, ...]


def _players(entities: Sequence[EntitySnapshot]) -> list[EntitySnapshot]:
    return [entity for entity in entities if entity.domain == _MEDIA_DOMAIN]


def _named_players(text: str, players: Sequence[EntitySnapshot]) -> list[EntitySnapshot]:
    key = normalize_for_compare(text)
    found = []
    for player in players:
        names = (player.friendly_name, *player.aliases)
        if any(normalize_for_compare(name) in key for name in names if name):
            found.append(player)
    return found


def named_playback_players(
    request: MediaRequest, players: Sequence[EntitySnapshot]
) -> list[EntitySnapshot]:
    """Reuse the parser's longest registry-name spans for playback targets."""
    from .nlu.language_frontend import tokenize_language
    from .nlu.self_correction import utterance_fields

    fields, _ = utterance_fields(request.text, players)
    words = [token for token in tokenize_language(request.text) if token.is_word or token.is_number]
    source_tokens = [
        token for index, token in enumerate(words)
        if index in request.source_positions
    ]
    named_ids = {
        entity_id
        for item in fields
        if item.kind == "target" and not any(
            token.start < item.end and item.start < token.end for token in source_tokens
        )
        for entity_id in item.registry_ids
    }
    return [player for player in players if player.entity_id in named_ids]


def _room_players(
    text: str,
    entities: Sequence[EntitySnapshot],
    players: Sequence[EntitySnapshot],
) -> tuple[str | None, list[EntitySnapshot]]:
    """Return the grounded place label and players constrained by it."""
    resolved = resolve_semantic_place(text, list(entities))
    if resolved is None:
        return None, []
    _, place = resolved
    # ``hier`` is bound by ``resolve_media_player`` to the satellite area.
    if place.kind is PlaceKind.HERE:
        return None, []
    return place.label, [player for player in players if place.contains(player)]


def _match_source(words: Sequence[str], sources: Sequence[str]) -> str | None:
    wanted = _source_keys(words)
    exact = [source for source in sources if wanted & _source_keys(_words(source))]
    if len(exact) == 1:
        return exact[0]
    return None


_NUMBER_WORDS = {
    "null": "0", "eins": "1", "ein": "1", "eine": "1", "zwei": "2",
    "drei": "3", "vier": "4", "fuenf": "5", "sechs": "6", "sieben": "7",
    "acht": "8", "neun": "9", "zehn": "10", "elf": "11", "zwoelf": "12",
}


def _source_keys(words: Sequence[str]) -> frozenset[str]:
    """Exact orthographic keys; joins and number words never add fuzziness."""
    normalized = tuple(_NUMBER_WORDS.get(word, word) for word in words)
    return frozenset({" ".join(normalized), "".join(normalized)})


def _listed(names: Sequence[str]) -> str:
    quoted = [f"„{name}“" for name in names]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " oder " + quoted[-1]


def resolve_media_player(
    request: MediaRequest,
    entities: Sequence[EntitySnapshot],
    *,
    satellite_area_id: str | None,
    match_source_lists: bool = True,
    named_players: Sequence[EntitySnapshot] | None = None,
) -> MediaPlayerResolution:
    """Resolve exactly one exposed player without guessing.

    Music Assistant reuses this target grounding but deliberately disables
    ``source_list`` matching: a library item is not a player input source.
    """
    players = _players(entities)
    if not players:
        return MediaPlayerResolution(None, "Ich finde kein Mediengerät.")
    if request.op != "play" and "radio" in _words(request.text):
        # A generic device genus remains typed.  A speaker in the local room
        # is not automatically a radio merely because it could play audio;
        # registry evidence must establish the requested kind.
        radios = [player for player in players if "radio" in entity_genera(player)]
        if not radios:
            return MediaPlayerResolution(
                None,
                "Ich finde kein als Radio freigegebenes Mediengerät. "
                "Ich habe nichts ausgeführt.",
            )
        players = radios
    place_label, in_room = _room_players(request.text, entities, players)
    room_named = place_label is not None
    scoped = in_room if room_named else players
    if named_players is None:
        named_players = (
            named_playback_players(request, players) if request.op == "play"
            else _named_players(request.text, players)
        )
    named_ids = {player.entity_id for player in named_players}
    named = [player for player in scoped if player.entity_id in named_ids]
    if named_ids and not named and request.op == "play":
        return MediaPlayerResolution(
            None, "Den genannten Lautsprecher finde ich dort nicht."
        )
    if room_named and not in_room:
        genus = "Radio" if "radio" in _words(request.text) else "Mediengerät"
        return MediaPlayerResolution(
            None, f"Im Bereich {place_label} finde ich kein {genus}."
        )
    if named:
        candidates = named
    elif room_named:
        candidates = in_room
        if not candidates:
            return MediaPlayerResolution(None, "In diesem Raum finde ich kein Mediengerät.")
    else:
        candidates = []
        if satellite_area_id is not None:
            # The voice satellite supplies the implicit place.  It is the
            # same hard constraint as a spoken room: an active player or a
            # matching source elsewhere must never make the resolver leave
            # that room silently.
            candidates = [
                player for player in players
                if player.area_id == satellite_area_id
            ]
            if not candidates:
                return MediaPlayerResolution(
                    None,
                    "Im Raum des Sprachsatelliten finde ich kein Mediengerät. "
                    "Ich habe nichts ausgeführt.",
                )
        elif match_source_lists and request.op == "play" and request.source_words:
            # A source is not a player selector.  Keep operation and source
            # in a typed dialog draft and ask for the missing place/player;
            # silently choosing whichever player happens to list that source
            # makes registry state override the spoken target structure.
            candidates = list(players) if len(players) == 1 else []
        if not candidates and request.op == "resume":
            candidates = [player for player in players if player.state == "paused"]
        if not candidates and request.op != "play":
            candidates = [player for player in players if player.state == "playing"]
            if not candidates and request.op in {
                "pause", "stop", "mute", "unmute", "next", "previous", "louder", "quieter", "off", "volume"
            }:
                return MediaPlayerResolution(None, "Gerade spielt nichts.")
    if len(candidates) > 1:
        playing = [player for player in candidates if player.state == "playing"]
        if len(playing) == 1 and request.op != "play":
            candidates = playing
    if len(candidates) != 1:
        options = candidates or players
        name_keys = [tuple(_words(player.friendly_name)) for player in options]
        name_counts = Counter(name_keys)
        labels = [
            f"{player.friendly_name} ({player.area_name})"
            if player.area_name and name_counts[key] > 1
            else player.friendly_name
            for player, key in zip(options, name_keys, strict=True)
        ]
        return MediaPlayerResolution(
            None,
            f"Welches Gerät meinst du: {_listed(labels)}?",
            question=True,
            candidates=tuple(options),
        )
    return MediaPlayerResolution(candidates[0])


def resolve_media(
    request: MediaRequest,
    entities: Sequence[EntitySnapshot],
    *,
    satellite_area_id: str | None,
) -> MediaResolution:
    """The plan for one media command, or the honest answer/question."""
    if request.op == "play" and "enqueue" in request.explicit_fields:
        return MediaResolution(
            None,
            "Dieser normale Medienplayer unterstützt keinen sicher geprüften "
            "Warteschlangenmodus; ich habe nichts gestartet.",
        )
    target = resolve_media_player(
        request, entities, satellite_area_id=satellite_area_id, match_source_lists=True
    )
    if target.player is None:
        return MediaResolution(None, target.spoken, target.question)
    player = target.player
    name = player.friendly_name
    if request.op == "pause":
        if not supports_media(player, MediaCapability.PAUSE):
            return MediaResolution(None, f"{name} unterstützt Pause nicht.")
        return MediaResolution(ServiceCallPlan(_MEDIA_DOMAIN, "media_pause", player.entity_id), f"{name} pausiert.")
    if request.op == "stop":
        if not supports_media(player, MediaCapability.STOP):
            return MediaResolution(None, f"{name} unterstützt Stoppen nicht.")
        return MediaResolution(ServiceCallPlan(_MEDIA_DOMAIN, "media_stop", player.entity_id), f"{name} gestoppt.")
    if request.op in {"mute", "unmute"}:
        if not supports_media(player, MediaCapability.VOLUME_MUTE):
            return MediaResolution(None, f"{name} unterstützt Stummschalten nicht.")
        muted = request.op == "mute"
        return MediaResolution(
            ServiceCallPlan(_MEDIA_DOMAIN, "volume_mute", player.entity_id, {"is_volume_muted": muted}),
            f"{name} ist {'stumm' if muted else 'nicht mehr stumm'}.",
        )
    if request.op == "off":
        if player.state in {"off", "standby"}:
            return MediaResolution(None, f"{name} ist bereits aus.")
        if supports_media(player, MediaCapability.PAUSE):
            return MediaResolution(
                ServiceCallPlan(_MEDIA_DOMAIN, "media_pause", player.entity_id),
                f"{name} pausiert.",
            )
        if supports_media(player, MediaCapability.STOP):
            return MediaResolution(
                ServiceCallPlan(_MEDIA_DOMAIN, "media_stop", player.entity_id),
                f"{name} gestoppt.",
            )
        if supports_media(player, MediaCapability.TURN_OFF):
            return MediaResolution(
                ServiceCallPlan(_MEDIA_DOMAIN, "turn_off", player.entity_id),
                f"{name} ausgeschaltet.",
            )
        return MediaResolution(None, f"{name} unterstützt weder Pause, Stoppen noch Ausschalten.")
    if request.op == "on":
        if player.state == "playing":
            return MediaResolution(None, f"{name} spielt bereits.")
        if player.state == "off" and supports_media(player, MediaCapability.TURN_ON):
            return MediaResolution(
                ServiceCallPlan(_MEDIA_DOMAIN, "turn_on", player.entity_id),
                f"{name} eingeschaltet.",
            )
        if player.state in {"paused", "idle", "on", "standby"} and supports_media(
            player, MediaCapability.PLAY
        ):
            return MediaResolution(
                ServiceCallPlan(_MEDIA_DOMAIN, "media_play", player.entity_id),
                f"{name} spielt weiter.",
            )
        return MediaResolution(None, f"{name} kann so nicht eingeschaltet oder fortgesetzt werden.")
    if request.op == "resume":
        if not supports_media(player, MediaCapability.PLAY):
            return MediaResolution(None, f"{name} unterstützt Fortsetzen nicht.")
        return MediaResolution(ServiceCallPlan(_MEDIA_DOMAIN, "media_play", player.entity_id), f"{name} spielt weiter.")
    if request.op == "next":
        if not supports_media(player, MediaCapability.NEXT_TRACK):
            return MediaResolution(None, f"{name} unterstützt den nächsten Titel nicht.")
        return MediaResolution(
            ServiceCallPlan(_MEDIA_DOMAIN, "media_next_track", player.entity_id), f"{name}: nächster Titel."
        )
    if request.op == "previous":
        if not supports_media(player, MediaCapability.PREVIOUS_TRACK):
            return MediaResolution(None, f"{name} unterstützt den vorherigen Titel nicht.")
        return MediaResolution(
            ServiceCallPlan(_MEDIA_DOMAIN, "media_previous_track", player.entity_id), f"{name}: vorheriger Titel."
        )
    if request.op == "louder":
        if not supports_media(player, MediaCapability.VOLUME_STEP):
            return MediaResolution(None, f"{name} unterstützt Lautstärkeschritte nicht.")
        return MediaResolution(ServiceCallPlan(_MEDIA_DOMAIN, "volume_up", player.entity_id), f"{name} lauter.")
    if request.op == "quieter":
        if not supports_media(player, MediaCapability.VOLUME_STEP):
            return MediaResolution(None, f"{name} unterstützt Lautstärkeschritte nicht.")
        return MediaResolution(ServiceCallPlan(_MEDIA_DOMAIN, "volume_down", player.entity_id), f"{name} leiser.")
    if request.op == "volume":
        assert request.volume is not None
        if not supports_media(player, MediaCapability.VOLUME_SET):
            return MediaResolution(None, f"{name} unterstützt keine genaue Lautstärke.")
        return MediaResolution(
            ServiceCallPlan(_MEDIA_DOMAIN, "volume_set", player.entity_id, {"volume_level": request.volume / 100}),
            f"{name}: Lautstärke {request.volume} Prozent.",
        )
    sources = _sources(player)
    if request.source_words:
        # "Starte Radio Küche" can name this exact player; an exposed script
        # of that exact name has already had priority before this resolver.
        if (
            _source_keys(request.source_words) & _source_keys(_words(name))
            and _words(request.text)[:1] in (["starte"], ["start"])
        ):
            return resolve_media(
                MediaRequest("on", text=request.text), [player],
                satellite_area_id=player.area_id,
            )
        source = _match_source(request.source_words, sources)
        if source is None:
            spoken = _as_said(request.text, request.source_words)
            listed = f" Verfügbar: {_listed(sources)}." if sources else ""
            return MediaResolution(None, f"„{spoken}“ finde ich bei {name} nicht.{listed}")
        if not supports_media(player, MediaCapability.SELECT_SOURCE):
            return MediaResolution(None, f"{name} bietet {source} an, unterstützt aber keine Quellenwahl.")
        return MediaResolution(
            ServiceCallPlan(_MEDIA_DOMAIN, "select_source", player.entity_id, {"source": source}),
            f"{name} spielt {source}.",
        )
    last = player.attributes.get("source")
    if player.state in {"paused", "idle", "on", "standby"} and isinstance(last, str) and last:
        if last not in sources or not supports_media(player, MediaCapability.PLAY):
            return MediaResolution(
                None, f"Was soll {name} spielen? Die letzte Quelle ist nicht sicher fortsetzbar.",
                question=True,
            )
        return MediaResolution(ServiceCallPlan(_MEDIA_DOMAIN, "media_play", player.entity_id), f"{name} spielt {last}.")
    if player.state == "playing":
        return MediaResolution(None, f"{name} spielt schon {last or ''}".rstrip() + ".")
    if isinstance(last, str) and last in sources:
        if not supports_media(player, MediaCapability.SELECT_SOURCE):
            return MediaResolution(None, f"{name} unterstützt keine Quellenwahl.")
        return MediaResolution(
            ServiceCallPlan(_MEDIA_DOMAIN, "select_source", player.entity_id, {"source": last}),
            f"{name} spielt {last}.",
        )
    listed = f" Zum Beispiel: {_listed(sources[:4])}." if sources else ""
    return MediaResolution(None, f"Was soll {name} spielen?{listed}", question=True)


def media_source_as_said(request: MediaRequest, *, skip_words: int = 0) -> str:
    """Recover the recognized source spelling from its original token span."""
    from .nlu.language_frontend import tokenize_language

    words = request.source_words[skip_words:]
    if request.source_positions:
        positions = sorted(request.source_positions)[skip_words:]
        tokens = [token for token in tokenize_language(request.text) if token.is_word or token.is_number]
        if (
            positions
            and 0 <= positions[0] <= positions[-1] < len(tokens)
            and positions[-1] - positions[0] + 1 == len(positions)
            and tuple(tokens[index].canonical for index in positions) == words
        ):
            return request.text[tokens[positions[0]].start:tokens[positions[-1]].end]
    return _as_said(request.text, words)


def _as_said(text: str, words: Sequence[str]) -> str:
    """The words as the user spelled them ("Antenne 1", not "antenne 1")."""
    tokens = "".join(char if char.isalnum() else " " for char in text).split()
    keys = [normalize_for_compare(token) for token in tokens]
    for start in range(len(keys) - len(words) + 1):
        if keys[start:start + len(words)] == list(words):
            return " ".join(tokens[start:start + len(words)])
    return " ".join(words)


def _sources(player: EntitySnapshot) -> list[str]:
    raw = player.attributes.get("source_list")
    return [str(item) for item in raw] if isinstance(raw, (list, tuple)) else []


def now_playing(request: MediaRequest, entities: Sequence[EntitySnapshot], satellite_area_id: str | None) -> str:
    """"Was läuft gerade?" - title and artist, only what the attributes say."""
    players = _players(entities)
    named = _named_players(request.text, players)
    room_named, in_room = _room_players(request.text, entities, players)
    pool = named or (in_room if room_named else [p for p in players if p.state == "playing"])
    if not pool and satellite_area_id is not None:
        pool = [p for p in players if p.area_id == satellite_area_id and p.state == "playing"]
    if not pool:
        return "Gerade läuft nichts."
    parts = []
    for player in pool:
        if player.state != "playing":
            parts.append(f"{player.friendly_name} spielt gerade nicht")
            continue
        title = player.attributes.get("media_title")
        artist = player.attributes.get("media_artist")
        source = player.attributes.get("source")
        if title and artist and artist != title:
            parts.append(f"Auf {player.friendly_name} läuft „{title}“ von {artist}")
        elif title:
            parts.append(f"Auf {player.friendly_name} läuft „{title}“")
        elif source:
            parts.append(f"{player.friendly_name} spielt {source}; einen Titel meldet es nicht")
        else:
            parts.append(f"{player.friendly_name} spielt; einen Titel meldet es nicht")
    return "; ".join(parts) + "."



_OTHER_TARGET_WORDS = frozenset({
    "timer", "wecker", "skript", "script", "szene", "routine", "automation", "es", "ihn", "ihm",
})


def claims_other_target(
    text: str, entities: Sequence[EntitySnapshot], request: MediaRequest | None = None
) -> bool:
    """The sentence is for the established paths: it names a media player
    itself (except next/previous track, which only HomeIntent's media
    reading knows), another device, a timer/script/monitoring, or refers
    back with a pronoun ("Kannst du es pausieren?")."""
    words = _words(text)
    present = set(words)
    if present & _OTHER_TARGET_WORDS:
        return True
    key = " " + " ".join(words) + " "
    from .monitoring_management import _monitoring_noun  # noqa: PLC2701 - the one noun rule

    if any(_monitoring_noun(word)[0] for word in words):
        return True
    for entity in entities:
        for name in (entity.friendly_name, *entity.aliases):
            folded = " ".join(_words(name))
            if folded and f" {folded} " in key:
                if entity.domain != _MEDIA_DOMAIN:
                    return True
                if request is not None and request.op == "play" and request.source_words:
                    continue
                if not (present & (_NEXT_WORDS | _PREVIOUS_WORDS)):
                    return True
    return False
