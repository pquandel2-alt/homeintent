"""Optional Music Assistant integration: deterministic and fail closed."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import _ha_stub

_ha_stub.install()

from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeintent.entities import EntitySnapshot  # noqa: E402
from homeintent.media import MediaRequest, parse_media_request, resolve_media  # noqa: E402
from homeintent.music_assistant import (  # noqa: E402
    MusicAssistantPlan,
    async_resolve_music_assistant,
)
from homeintent.music_aliases import MediaAlias  # noqa: E402


def _player(
    entity_id: str = "media_player.wohnzimmer",
    *,
    area: str = "Wohnzimmer",
    state: str = "idle",
    integration: str | None = "music_assistant",
    config_entry_id: str | None = "mass-entry",
) -> EntitySnapshot:
    return EntitySnapshot(
        entity_id,
        "Wohnzimmer Lautsprecher",
        "media_player",
        state,
        area_id="living",
        area_name=area,
        attributes={"supported_features": 24509},
        capabilities=frozenset({
            "PAUSE", "PLAY", "STOP", "VOLUME_MUTE", "VOLUME_SET",
            "VOLUME_STEP", "SELECT_SOURCE", "NEXT_TRACK", "PREVIOUS_TRACK",
            "TURN_ON", "TURN_OFF",
        }),
        integration=integration,
        config_entry_id=config_entry_id,
    )


class Services:
    def __init__(self, response=None, *, search=True, play=True):
        self._available = set()
        if search:
            self._available.add(("music_assistant", "search"))
        if play:
            self._available.add(("music_assistant", "play_media"))
        if isinstance(response, Mapping):
            complete = {
                "artists": [], "albums": [], "tracks": [],
                "playlists": [], "radio": [],
            }
            complete.update(response)
            response = complete
        elif response is None:
            response = {
                "artists": [], "albums": [], "tracks": [],
                "playlists": [], "radio": [],
            }
        self.async_call = AsyncMock(return_value=response)

    def has_service(self, domain, service):
        return (domain, service) in self._available


def _hass(response=None, *, search=True, play=True):
    return SimpleNamespace(services=Services(response, search=search, play=play))


def _response(**items):
    response = {
        "artists": [], "albums": [], "tracks": [],
        "playlists": [], "radio": [],
    }
    response.update(items)
    return response


def _resolve(hass, request, entities, *, satellite_area_id):
    return asyncio.run(async_resolve_music_assistant(
        hass, request, entities, satellite_area_id=satellite_area_id
    ))


@pytest.mark.parametrize(
    ("text", "media_type", "name", "library_only"),
    [
        ("Spiel meine Playlist Entspannen in der Küche.", "playlist", ("entspannen",), True),
        ("Spiel den gespeicherten Sender Radio Bob.", "radio", ("radio", "bob"), True),
        ("Spiele das Album Jazz Night im Wohnzimmer.", "album", ("jazz", "night"), False),
        ("Spiele den Titel One.", "track", ("one",), False),
        ("Spiele Queen im Wohnzimmer.", None, ("queen",), False),
    ],
)
def test_parser_composes_media_type_and_name(text, media_type, name, library_only):
    request = parse_media_request(text)
    assert request is not None
    assert (request.media_type, request.source_words, request.library_only) == (
        media_type,
        name,
        library_only,
    )


def test_media_alias_parser_does_not_claim_named_procedures():
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    assert parse_media_alias_request("Speichere diesen Plan als Abendrunde") is None
    assert parse_media_alias_request(
        'Merke dir "Hitradio antenne 1 - 90er" als meinen 90er Sender'
    ) == MediaAliasRequest(
        "create",
        "90er Sender",
        "Hitradio antenne 1 - 90er",
        "radio",
        None,
    )
    assert parse_media_alias_request(
        "Merke dir Radio Bob als mein Urlaub Album"
    ) is None


@pytest.mark.parametrize(
    ("title", "expected_title"),
    [
        ('"Musik als Medizin"', "Musik als Medizin"),
        ("„Musik live im Studio“", "Musik live im Studio"),
        ("“Musik als Medizin”", "Musik als Medizin"),
        ("»Musik als Medizin«", "Musik als Medizin"),
        ("«Musik als Medizin»", "Musik als Medizin"),
    ],
)
def test_media_alias_keeps_structure_words_inside_quoted_titles(title, expected_title):
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    for scope, instance in (("", None), (" auf Wohnzimmer", "Wohnzimmer")):
        assert parse_media_alias_request(
            f"Merke dir {title}{scope} als meinen Lieblings Sender"
        ) == MediaAliasRequest("create", "Lieblings Sender", expected_title, "radio", instance)

    assert parse_media_alias_request('Merke dir "Musik als Medizin als meinen Sender') is None


@pytest.mark.parametrize("title", ['"Radio Gaga"', "„Radio Gaga“"])
def test_media_alias_does_not_infer_type_from_quoted_title(title):
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    assert parse_media_alias_request(
        f"Merke dir {title} als meinen Lieblings Titel"
    ) == MediaAliasRequest("create", "Lieblings Titel", "Radio Gaga", "track")
    assert parse_media_alias_request(f"Merke dir {title} als meinen Favoriten") is None


@pytest.mark.parametrize("possessive", ["", "meinen "])
def test_media_alias_ignores_type_words_inside_quoted_alias(possessive):
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    assert parse_media_alias_request(
        f'Merke dir "Radio Gaga" als {possessive}„Radio Abend“ Titel'
    ) == MediaAliasRequest("create", "Radio Abend Titel", "Radio Gaga", "track")
    assert parse_media_alias_request(
        f'Merke dir "Radio Gaga" als {possessive}„Radio Abend“'
    ) is None


@pytest.mark.parametrize("alias", ['"Mein Abend" Sender', 'meinen „Mein Abend“ Sender'])
def test_media_alias_preserves_possessive_inside_quoted_name(alias):
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    assert parse_media_alias_request(
        f'Merke dir "Radio Bob" als {alias}'
    ) == MediaAliasRequest("create", "Mein Abend Sender", "Radio Bob", "radio")


@pytest.mark.parametrize("title", ['"\'Round Midnight"', "„'Round Midnight“"])
def test_media_alias_preserves_literal_apostrophes_in_quoted_titles(title):
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    assert parse_media_alias_request(
        f"Merke dir {title} als meinen Lieblings Titel"
    ) == MediaAliasRequest("create", "Lieblings Titel", "'Round Midnight", "track")

@pytest.mark.parametrize(
    "text",
    [
        "Merke dir als meinen Lieblings Sender",
        'Merke dir "" als meinen Lieblings Sender',
        'Merke dir "" auf Studio als meinen Lieblings Sender',
        "Merke dir » « auf Studio als meinen Lieblings Sender",
        "Merke dir Radio Bob auf als meinen Lieblings Sender",
        'Merke dir "Queen" auf als meinen Lieblings Künstler',
    ],
)
def test_media_alias_requires_a_title_and_complete_instance_scope(text):
    from homeintent.music_aliases import parse_media_alias_request

    assert parse_media_alias_request(text) is None


@pytest.mark.parametrize("include_player", [False, True])
def test_media_alias_instance_ignores_non_player_entities(include_player):
    from homeintent.music_aliases import MediaAliasRequest, resolve_music_assistant_instance

    player = _player()
    sensor = replace(player, entity_id="sensor.ma", domain="sensor", config_entry_id="other-entry")
    entities = [sensor, player] if include_player else [sensor]
    request = MediaAliasRequest("create", "Lieblings Sender", "Radio Bob", "radio", player.friendly_name)

    result = resolve_music_assistant_instance(request, entities, satellite_area_id=None)

    assert result.config_entry_id == (player.config_entry_id if include_player else None)
    assert result.player_entity_id == (player.entity_id if include_player else None)
    assert not result.candidates


@pytest.mark.parametrize("followup", [False, True])
@pytest.mark.parametrize("named_count", [0, 1, 2])
def test_media_alias_instance_prefers_player_names_over_room_names(named_count, followup):
    from homeintent.music_aliases import (
        MediaAliasRequest,
        PendingMediaAliasInstanceSelection,
        resolve_music_assistant_instance,
        select_music_assistant_instance,
    )

    room_player = replace(_player(), area_name="Studio", friendly_name="Deckenbox")
    other_players = [
        replace(_player(f"media_player.box_{index}", config_entry_id=f"instance-{index}"),
                friendly_name="Studio")
        for index in range(named_count)
    ]
    request = MediaAliasRequest("create", "Abend Sender", "Radio Bob", "radio", "Studio")

    players = [room_player, *other_players]
    if followup:
        # Force the dialog even when the room spelling alone would be unique.
        original = replace(request, instance_hint="Unbekannte Box")
        offered = resolve_music_assistant_instance(original, players, satellite_area_id=None)
        pending = PendingMediaAliasInstanceSelection(original, "admin", offered.candidates)
        result = select_music_assistant_instance("Studio.", pending, players)
    else:
        result = resolve_music_assistant_instance(request, players, satellite_area_id=None)

    if named_count == 2:
        assert result.config_entry_id is None
        assert [candidate.player_entity_id for candidate in result.candidates] == [
            player.entity_id for player in other_players
        ]
    else:
        expected = other_players[0] if other_players else room_player
        assert result.config_entry_id == expected.config_entry_id
        assert result.player_entity_id == expected.entity_id


@pytest.mark.parametrize("change", ["removed", "moved"])
def test_alias_clarification_does_not_select_surviving_namesake(change):
    from homeintent.music_aliases import (
        MediaAliasRequest,
        PendingMediaAliasInstanceSelection,
        resolve_music_assistant_instance,
        select_music_assistant_instance,
    )

    first = replace(_player(), friendly_name="Studio")
    second = replace(_workshop_player(), friendly_name="Studio")
    request = MediaAliasRequest("create", "Abend Sender", "Radio Bob", "radio", "Studio")
    offered = resolve_music_assistant_instance(request, [first, second], satellite_area_id=None)
    pending = PendingMediaAliasInstanceSelection(request, "admin", offered.candidates)
    players = [second]
    if change == "moved":
        players.append(replace(first, config_entry_id="new-instance"))

    result = select_music_assistant_instance("Studio", pending, players)

    assert result.config_entry_id is None
    assert result.player_entity_id is None


def test_media_alias_recognizes_instance_after_a_quoted_single_word_title():
    from homeintent.music_aliases import MediaAliasRequest, parse_media_alias_request

    assert parse_media_alias_request(
        'Merke dir "Queen" auf Studio als meinen Lieblings Künstler'
    ) == MediaAliasRequest("create", "Lieblings Künstler", "Queen", "artist", "Studio")


@pytest.mark.parametrize(
    ("text", "expected_type"),
    [
        ("Merke dir Radio Bob als meinen Rock Sender Album", None),
        ("Merke dir Bob als meinen Rock Album Sender", None),
        ("Merke dir Radio Bob als meinen Rock Favoriten", "radio"),
        ("Merke dir Radio Bob als meinen Rock Radio Sender", "radio"),
    ],
)
def test_media_alias_distinguishes_conflicting_types_from_missing_type(text, expected_type):
    from homeintent.music_aliases import parse_media_alias_request

    request = parse_media_alias_request(text)
    if expected_type is None:
        assert request is None
    else:
        assert request is not None and request.media_type == expected_type


@pytest.mark.parametrize(
    ("text", "queue_mode"),
    [
        ("Spiel als Nächstes den Titel One im Wohnzimmer.", "next"),
        ("Spiel den Titel One zur Warteschlange hinzu.", "add"),
        ("Spiel den Titel One und ersetze die Warteschlange.", "replace"),
    ],
)
def test_parser_composes_closed_queue_modes(text, queue_mode):
    request = parse_media_request(text)

    assert request is not None
    assert request.source_words == ("one",)
    assert request.media_type == "track"
    assert request.enqueue == queue_mode


def test_typed_music_plan_rejects_unknown_queue_mode():
    with pytest.raises(ValueError, match="queue"):
        MusicAssistantPlan(
            operation="play",
            media_type="track",
            query="One",
            media_id="library://track/1",
            target_player="media_player.wohnzimmer",
            queue_mode="unsafe",
            resolution_source="test",
            unique=True,
        )


@pytest.mark.parametrize(
    ("text", "op"),
    [
        ("Stoppe die Musik.", "stop"),
        ("Schalte die Musik stumm.", "mute"),
        ("Mach den Ton wieder an.", "unmute"),
        ("Spiel dort weiter.", "resume"),
    ],
)
def test_transport_meanings_are_composed(text, op):
    request = parse_media_request(text)
    assert request is not None and request.op == op


@pytest.mark.parametrize(
    ("op", "service", "data"),
    [
        ("stop", "media_stop", {}),
        ("mute", "volume_mute", {"is_volume_muted": True}),
        ("unmute", "volume_mute", {"is_volume_muted": False}),
    ],
)
def test_transport_plans_use_standard_media_player_services(op, service, data):
    result = resolve_media(MediaRequest(op), [_player(state="playing")], satellite_area_id="living")
    assert result.plan is not None
    assert (result.plan.domain, result.plan.service, result.plan.data) == ("media_player", service, data)


def test_music_assistant_is_optional_and_missing_service_never_writes():
    hass = _hass(search=False, play=False)
    result = _resolve(
        hass,
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )
    assert result is not None and result.plan is None
    assert "nicht verfügbar" in result.spoken
    hass.services.async_call.assert_not_awaited()


def test_missing_play_capability_never_even_searches():
    hass = _hass(search=True, play=False)
    result = _resolve(
        hass,
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )
    assert result is not None and result.plan is None
    hass.services.async_call.assert_not_awaited()


@pytest.mark.parametrize(("search", "play"), [(False, True), (True, False)])
def test_radio_prefix_requires_both_music_assistant_actions(search, play):
    hass = _hass(search=search, play=play)
    request = parse_media_request("Spiele Radio Bob auf dem Wohnzimmer Lautsprecher.")

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is None
    assert "Music Assistant ist nicht verfügbar" in result.spoken
    hass.services.async_call.assert_not_awaited()


def test_library_service_failure_is_reported_without_a_write():
    hass = _hass()
    hass.services.async_call.side_effect = HomeAssistantError("provider detail")

    result = _resolve(
        hass,
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert result.spoken == (
        "Die Music-Assistant-Bibliothek ist gerade nicht erreichbar; "
        "ich habe nichts gestartet."
    )
    hass.services.async_call.assert_awaited_once()


def test_library_search_timeout_is_bounded_and_never_builds_a_plan(monkeypatch):
    import homeintent.music_assistant as adapter

    hass = _hass()

    async def blocked(*_args, **_kwargs):
        await asyncio.Event().wait()

    hass.services.async_call = AsyncMock(side_effect=blocked)
    monkeypatch.setattr(adapter, "SEARCH_TIMEOUT_SECONDS", 0.01)

    result = _resolve(
        hass,
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert result.spoken == (
        "Die Music-Assistant-Bibliothek antwortet gerade nicht; "
        "ich habe nichts gestartet."
    )


@pytest.mark.parametrize("has_partial_match", [False, True])
def test_numeric_search_variants_share_one_timeout_budget(monkeypatch, has_partial_match):
    import homeintent.music_assistant as adapter

    hass = _hass()

    async def first_response_then_block(_domain, _service, data, **_kwargs):
        if data["name"] == "eins live":
            radio = [{"name": "1LIVE", "uri": "library://radio/one"}] if has_partial_match else []
            return _response(radio=radio)
        await asyncio.Event().wait()

    hass.services.async_call = AsyncMock(side_effect=first_response_then_block)
    monkeypatch.setattr(adapter, "SEARCH_TIMEOUT_SECONDS", 0.01)

    result = _resolve(
        hass,
        MediaRequest("play", ("eins", "live"), text="Spiele eins live."),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert "antwortet gerade nicht" in result.spoken
    assert hass.services.async_call.await_count == 2


def test_library_search_cancellation_is_never_swallowed():
    hass = _hass()
    hass.services.async_call.side_effect = asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        _resolve(
            hass,
            MediaRequest("play", ("queen",), media_type="artist"),
            [_player()],
            satellite_area_id="living",
        )


def test_service_disappearing_after_capability_check_fails_closed():
    hass = _hass()
    hass.services.async_call.side_effect = HomeAssistantError("service disappeared")

    result = _resolve(
        hass,
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert "nicht erreichbar" in result.spoken


@pytest.mark.parametrize("response", [None, [], {"tracks": "not-a-list"}])
def test_malformed_search_response_fails_closed(response):
    hass = _hass()
    hass.services.async_call.return_value = response

    result = _resolve(
        hass,
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert "keine gültige Suchantwort" in result.spoken


def test_empty_well_formed_search_response_reports_no_match():
    result = _resolve(
        _hass(),
        MediaRequest("play", ("queen",), media_type="artist"),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert "finde ich" in result.spoken


def test_unexpected_failure_does_not_poison_the_next_search():
    hass = _hass()
    successful = {
        "artists": [{"name": "Queen", "uri": "library://artist/1"}],
        "albums": [], "tracks": [], "playlists": [], "radio": [],
    }
    hass.services.async_call.side_effect = [RuntimeError("unexpected"), successful]
    request = MediaRequest("play", ("queen",), media_type="artist")

    with pytest.raises(RuntimeError, match="unexpected"):
        _resolve(hass, request, [_player()], satellite_area_id="living")
    recovered = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert recovered is not None and recovered.plan is not None


def test_exact_saved_radio_becomes_typed_plan_not_a_direct_url():
    hass = _hass({"radio": [{"name": "Radio Bob", "uri": "library://radio/42"}]})
    request = MediaRequest(
        "play", ("radio", "bob"), text="Spiel den gespeicherten Sender Radio Bob.",
        media_type="radio", library_only=True,
    )
    result = _resolve(
        hass, request, [_player()], satellite_area_id="living"
    )
    assert result is not None and result.plan is not None
    assert (result.plan.domain, result.plan.service, result.plan.entity_id) == (
        "music_assistant", "play_media", "media_player.wohnzimmer"
    )
    assert result.plan.data == {
        "media_id": "library://radio/42", "media_type": "radio", "enqueue": "replace"
    }
    call = hass.services.async_call.await_args
    assert call.args == (
        "music_assistant", "search",
        {
            "config_entry_id": "mass-entry", "name": "Radio Bob", "media_type": "radio",
            "limit": 10, "library_only": True,
        },
    )
    assert call.kwargs == {
        "blocking": True, "return_response": True, "context": None,
    }


def test_queue_mode_reaches_typed_plan_and_service_data():
    hass = _hass({"tracks": [{"name": "One", "uri": "library://track/1"}]})
    request = MediaRequest(
        "play", ("one",), text="Spiel als Nächstes den Titel One.",
        media_type="track", enqueue="next",
    )

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is not None and result.media_plan is not None
    assert result.media_plan.queue_mode == "next"
    assert result.plan.data["enqueue"] == "next"


def test_unknown_queue_mode_fails_before_search():
    hass = _hass({"tracks": [{"name": "One", "uri": "library://track/1"}]})

    result = _resolve(
        hass,
        MediaRequest("play", ("one",), media_type="track", enqueue="unsafe"),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None
    assert "nichts gestartet" in result.spoken
    hass.services.async_call.assert_not_awaited()


def test_similar_radio_is_not_selected():
    hass = _hass({"radio": [{"name": "Radio Bobby", "uri": "library://radio/43"}]})
    request = MediaRequest("play", ("radio", "bob"), media_type="radio", library_only=True)
    result = _resolve(
        hass, request, [_player()], satellite_area_id="living"
    )
    assert result is not None and result.plan is None
    assert "nicht" in result.spoken


def test_artist_and_track_with_same_name_are_ambiguous():
    hass = _hass({
        "artists": [{"name": "Queen", "uri": "library://artist/1"}],
        "tracks": [{"name": "Queen", "uri": "library://track/2"}],
    })
    result = _resolve(
        hass, MediaRequest("play", ("queen",), text="Spiele Queen."), [_player()],
        satellite_area_id="living",
    )
    assert result is not None and result.plan is None and result.question
    assert "Künstler" in result.spoken and "Titel" in result.spoken
    assert result.pending is not None and result.pending.stage == "media_type"


def test_two_exact_tracks_never_start_one_arbitrarily():
    hass = _hass({
        "tracks": [
            {"name": "One", "uri": "library://track/1"},
            {"name": "One", "uri": "library://track/2"},
        ],
    })
    result = _resolve(
        hass, MediaRequest("play", ("one",), media_type="track"), [_player()],
        satellite_area_id="living",
    )
    assert result is not None and result.plan is None and result.question


def test_multiple_players_in_room_never_pick_first():
    hass = _hass()
    players = [_player(), _player("media_player.wohnzimmer_zwei")]
    result = _resolve(
        hass, MediaRequest("play", ("queen",), text="Spiele Queen im Wohnzimmer."), players,
        satellite_area_id=None,
    )
    assert result is not None and result.plan is None and result.question
    hass.services.async_call.assert_not_awaited()


def test_unavailable_player_and_untrusted_uri_fail_closed():
    unavailable = _resolve(
        _hass(), MediaRequest("play", ("queen",)), [_player(state="unavailable")],
        satellite_area_id="living",
    )
    assert unavailable is not None and unavailable.plan is None

    hass = _hass({"tracks": [{"name": "Queen", "uri": "https://evil.invalid/live"}]})
    unsafe = _resolve(
        hass, MediaRequest("play", ("queen",), media_type="track"), [_player()],
        satellite_area_id="living",
    )
    assert unsafe is not None and unsafe.plan is None
    assert "sichere Media-ID" in unsafe.spoken


def test_direct_url_is_never_searched_or_played():
    hass = _hass()
    result = _resolve(
        hass,
        MediaRequest("play", ("https", "evil", "invalid", "live"), text="Spiel https://evil.invalid/live"),
        [_player()],
        satellite_area_id="living",
    )
    assert result is not None and result.plan is None
    hass.services.async_call.assert_not_awaited()


def test_conversation_searches_then_executes_typed_plan(monkeypatch, tmp_path):
    from dataclasses import replace

    from _testhaus import HouseConversation, house_entities

    entities = [
        replace(item, integration="music_assistant", config_entry_id="mass-entry")
        if item.entity_id == "media_player.kuechenradio" else item
        for item in house_entities()
    ]
    house = HouseConversation(monkeypatch, entities=entities)
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        playlists=[{"name": "Entspannen", "uri": "library://playlist/7"}]
    )

    turn = house.say("Spiel meine Playlist Entspannen in der Küche.")

    assert [(domain, service) for domain, service, _data in turn.calls] == [
        ("music_assistant", "search"),
        ("music_assistant", "play_media"),
    ]
    assert turn.calls[1][2] == {
        "media_id": "library://playlist/7",
        "media_type": "playlist",
        "enqueue": "replace",
        "entity_id": "media_player.kuechenradio",
    }


def test_named_music_assistant_player_is_a_target_not_a_routing_blocker(monkeypatch):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "One", "uri": "library://track/1"}]
    )

    turn = house.say("Spiele den Titel One auf Wohnzimmer Lautsprecher.")

    assert turn.calls[-1][:2] == ("music_assistant", "play_media")
    assert turn.calls[-1][2]["entity_id"] == "media_player.wohnzimmer"


def test_dialog_selects_artist_without_reusing_ambiguous_result(monkeypatch):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        artists=[{"name": "Queen", "uri": "library://artist/1"}],
        tracks=[{"name": "Queen", "uri": "library://track/2"}],
    )

    first = house.say("Spiele Queen im Wohnzimmer.")
    second = house.say("Den Künstler.")

    assert "Welche meinst du?" in first.speech
    assert [(domain, service) for domain, service, _data in first.calls] == [
        ("music_assistant", "search")
    ]
    assert [(domain, service) for domain, service, _data in second.calls] == [
        ("music_assistant", "search"), ("music_assistant", "play_media")
    ]
    assert second.calls[-1][2]["media_id"] == "library://artist/1"


def test_dialog_resolves_pronoun_plus_room_to_one_player(monkeypatch):
    from dataclasses import replace

    from _testhaus import HouseConversation

    living = replace(_player(), friendly_name="Wohnzimmer Box")
    kitchen = replace(
        _player("media_player.kueche", area="Küche"),
        friendly_name="Küchenbox",
        area_id="kitchen",
    )
    house = HouseConversation(monkeypatch, entities=[living, kitchen])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "One", "uri": "library://track/1"}]
    )

    first = house.say("Spiele den Titel One.")
    second = house.say("Spiel es im Wohnzimmer.")

    assert first.speech.startswith("Welches Gerät meinst du:") and len(first.calls) == 0
    assert second.calls[-1][:2] == ("music_assistant", "play_media")
    assert second.calls[-1][2]["entity_id"] == "media_player.wohnzimmer"


def test_media_selection_cannot_be_taken_over_by_another_user(monkeypatch):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        artists=[{"name": "Queen", "uri": "library://artist/1"}],
        tracks=[{"name": "Queen", "uri": "library://track/2"}],
    )
    assert "Welche meinst du?" in house.say("Spiele Queen im Wohnzimmer.").speech

    house.user = "anna"
    foreign = house.say("Den Künstler.")
    assert not any(service == "play_media" for _domain, service, _data in foreign.calls)

    house.user = "admin"
    owner = house.say("Den Künstler.")
    assert owner.calls[-1][:2] == ("music_assistant", "play_media")


def test_confirmed_personal_media_alias_is_revalidated_before_playback(
    monkeypatch, tmp_path
):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )

    preview = house.say("Merke dir Radio Bob als meinen Rocksender.")
    assert "Soll ich" in preview.speech
    assert not (tmp_path / ".storage/homeintent_music_aliases.json").exists()
    saved = house.say("Ja")
    assert "Gespeichert" in saved.speech

    played = house.say("Spiele meinen Rocksender im Wohnzimmer.")
    assert [(domain, service) for domain, service, _data in played.calls] == [
        ("music_assistant", "search"),
        ("music_assistant", "play_media"),
    ]
    assert played.calls[-1][2]["media_id"] == "library://radio/42"


@pytest.mark.parametrize(
    ("title", "spoken_title"),
    [
        ("Hitradio antenne 1 - 90er", '"Hitradio antenne 1 - 90er"'),
        ("Musik als Medizin", '"Musik als Medizin"'),
        ("Musik als Medizin", "»Musik als Medizin«"),
        ("Musik als Medizin", "«Musik als Medizin»"),
        ("Musik als Medizin", "“Musik als Medizin”"),
    ],
)
def test_media_alias_accepts_type_in_spoken_alias_and_plays_it(monkeypatch, tmp_path, title, spoken_title):
    """Regression for #40: the MA title itself need not start with its type."""
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[
            {
                "name": title,
                "uri": "library://radio/90er",
            }
        ]
    )

    preview = house.say(f"Merke dir {spoken_title} als meinen 90er Sender")
    assert preview.calls
    for domain, service, data in preview.calls:
        assert (domain, service) == ("music_assistant", "search")
        assert data["media_type"] == "radio"
    assert preview.calls[0][2]["name"] == title
    assert "Soll ich" in preview.speech
    assert house.say("Ja").speech.startswith("Gespeichert")

    played = house.say("Spiele meinen 90er Sender im Wohnzimmer")

    assert played.calls[-1][:2] == ("music_assistant", "play_media")
    assert played.calls[-1][2]["entity_id"] == "media_player.wohnzimmer"
    assert played.calls[-1][2]["media_id"] == "library://radio/90er"


@pytest.mark.parametrize(
    ("include_radio", "utterance", "expected_type"),
    [
        (False, "Spiele meinen Feierabend Sender im Wohnzimmer", None),
        (True, "Spiele meinen Feierabend Sender im Wohnzimmer", "radio"),
        (True, "Spiele meinen Feierabend im Wohnzimmer", "album"),
    ],
)
def test_owned_media_alias_lookup_respects_spoken_type(
    monkeypatch, include_radio, utterance, expected_type
):
    from homeintent.music_aliases import MediaAliasStore

    request = parse_media_request(utterance)
    assert request is not None
    album = MediaAlias(
        "Feierabend", "user", "mass-entry", "album", "Feierabend", "library://album/1", ""
    )
    radio = MediaAlias(
        "Feierabend Sender", "user", "mass-entry", "radio", "Feierabend FM", "library://radio/2", ""
    )
    aliases = (album, radio) if include_radio else (album,)
    store = object.__new__(MediaAliasStore)
    monkeypatch.setattr(store, "async_list", AsyncMock(return_value=aliases))

    result = asyncio.run(
        store.async_find_owned(
            " ".join(request.source_words), "user", media_type=request.media_type
        )
    )

    assert result == {None: None, "album": album, "radio": radio}[expected_type]


@pytest.mark.parametrize(
    ("title", "utterance"),
    [
        ("Radio Bob", "Merke dir Radio Bob als meinen Rocksender."),
        ("Bob", 'Merke dir "Bob" als meinen Feierabend Sender.'),
    ],
)
def test_media_alias_no_confirmation_no_write(monkeypatch, tmp_path, title, utterance):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": title, "uri": "library://radio/42"}]
    )

    preview = house.say(utterance)
    assert "Soll ich" in preview.speech
    rejected = house.say("Nein")

    assert "nichts geändert" in rejected.speech
    assert not rejected.calls
    assert not house.say("Ja").calls
    assert not (tmp_path / ".storage/homeintent_music_aliases.json").exists()


def test_media_alias_is_revalidated_after_confirmation_before_save(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )
    assert "Soll ich" in house.say("Merke dir Radio Bob als meinen Rocksender.").speech
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/replaced"}]
    )

    confirmed = house.say("Ja")

    assert "nicht mehr eindeutig gültig" in confirmed.speech
    assert not (tmp_path / ".storage/homeintent_music_aliases.json").exists()


def test_stale_media_alias_never_starts_playback(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )
    house.say("Merke dir Radio Bob als meinen Rocksender.")
    house.say("Ja")
    house.entity.hass.services.async_call.return_value = _response()

    stale = house.say("Spiele meinen Rocksender im Wohnzimmer.")

    assert "nicht mehr eindeutig gültig" in stale.speech
    assert not any(service == "play_media" for _domain, service, _data in stale.calls)


def test_media_alias_is_user_scoped_and_admin_can_delete_it(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(
        monkeypatch, entities=[_player()], user="anna"
    )
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )
    house.say("Merke dir Radio Bob als meinen Rocksender.")
    house.say("Ja")

    house.user = "admin"
    not_owned = house.say("Spiele meinen Rocksender im Wohnzimmer.")
    assert not any(service == "play_media" for _domain, service, _data in not_owned.calls)
    preview = house.say("Vergiss den Medienalias Rocksender.")
    assert "löschen" in preview.speech
    deleted = house.say("Ja")
    assert "wurde gelöscht" in deleted.speech


def test_media_alias_delete_confirmation_uses_exact_record_cas(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )
    house.say("Merke dir Radio Bob als meinen Rocksender.")
    house.say("Ja")
    assert "löschen" in house.say("Vergiss den Medienalias Rocksender.").speech
    path = tmp_path / ".storage/homeintent_music_aliases.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["aliases"][0]["media_id"] = "library://radio/replaced"
    path.write_text(json.dumps(document), encoding="utf-8")

    refused = house.say("Ja")

    assert "inzwischen geändert" in refused.speech
    assert json.loads(path.read_text(encoding="utf-8"))["aliases"]


def test_anonymous_or_conflicting_media_alias_is_rejected(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(
        monkeypatch, entities=[_player()], user=None
    )
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    anonymous = house.say("Merke dir Radio Bob als meinen Rocksender.")
    assert "angemeldete Personen" in anonymous.speech
    house.user = "admin"
    collision = house.say("Merke dir Radio Bob als meinen Wohnzimmer Lautsprecher.")
    assert "kollidiert" in collision.speech


def test_media_alias_rejects_authenticated_user_name(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()], user="admin")
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))

    async def get_users():
        return [
            SimpleNamespace(id="admin", name="Philipp", is_admin=True),
            SimpleNamespace(id="anna", name="Anna", is_admin=False),
        ]

    house.entity.hass.auth.async_get_users = get_users
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)

    collision = house.say("Merke dir Radio Bob als meinen Philipp.")

    assert "bereits belegt" in collision.speech
    house.entity.hass.services.async_call.assert_not_awaited()


def _workshop_player() -> EntitySnapshot:
    return EntitySnapshot(
        "media_player.werkstatt",
        "Werkstatt Lautsprecher",
        "media_player",
        "idle",
        area_id="workshop",
        area_name="Werkstatt",
        integration="music_assistant",
        config_entry_id="mass-workshop",
    )


def test_media_alias_selects_one_of_two_instances_over_two_turns(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    players = [_player(config_entry_id="mass-living"), _workshop_player()]
    house = HouseConversation(monkeypatch, entities=players)
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )

    choice = house.say("Merke dir Radio Bob als meinen Rocksender.")
    assert "Wohnzimmer" in choice.speech and "Werkstatt" in choice.speech
    assert not (tmp_path / ".storage/homeintent_music_aliases.json").exists()
    house.entity.hass.services.async_call.reset_mock()

    preview = house.say("Wohnzimmer.")
    assert "Soll ich" in preview.speech
    search = house.entity.hass.services.async_call.await_args
    assert search.args[2]["config_entry_id"] == "mass-living"
    house.say("Ja.")
    document = json.loads(
        (tmp_path / ".storage/homeintent_music_aliases.json").read_text(encoding="utf-8")
    )
    assert document["aliases"][0]["config_entry_id"] == "mass-living"


def test_media_alias_explicit_room_resolves_instance_without_selection(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    house = HouseConversation(
        monkeypatch,
        entities=[_player(config_entry_id="mass-living"), _workshop_player()],
    )
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )

    preview = house.say(
        "Merke dir Radio Bob für Werkstatt als meinen Werkstattsender."
    )

    assert "Soll ich" in preview.speech
    assert house.entity.hass.services.async_call.await_args.args[2]["config_entry_id"] == "mass-workshop"


def test_media_alias_explicit_player_and_existing_group_resolve_exact_instances(
    monkeypatch, tmp_path
):
    from dataclasses import replace
    from _testhaus import HouseConversation

    living = _player(config_entry_id="mass-living")
    group = replace(
        _workshop_player(),
        entity_id="media_player.werkstatt_gruppe",
        friendly_name="Werkstatt Gruppe",
    )
    house = HouseConversation(monkeypatch, entities=[living, group])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )

    player_preview = house.say(
        "Merke dir Radio Bob für Wohnzimmer Lautsprecher als meinen Rocksender."
    )
    assert "Soll ich" in player_preview.speech
    assert house.entity.hass.services.async_call.await_args.args[2]["config_entry_id"] == "mass-living"
    house.say("Nein.")

    group_preview = house.say(
        "Merke dir Radio Bob für Werkstatt Gruppe als meinen Werkstattsender."
    )
    assert "Soll ich" in group_preview.speech
    assert house.entity.hass.services.async_call.await_args.args[2]["config_entry_id"] == "mass-workshop"


def test_media_alias_never_crosses_music_assistant_instances_on_playback(
    monkeypatch, tmp_path
):
    from _testhaus import HouseConversation

    house = HouseConversation(
        monkeypatch,
        entities=[_player(config_entry_id="mass-living"), _workshop_player()],
    )
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )
    house.say("Merke dir Radio Bob für Wohnzimmer als meinen Rocksender.")
    house.say("Ja.")
    house.entity.hass.services.async_call.reset_mock()

    refused = house.say("Spiele meinen Rocksender in der Werkstatt.")

    assert "gehört nicht" in refused.speech
    assert not any(service == "play_media" for _domain, service, _data in refused.calls)


def test_media_alias_instance_selection_is_user_bound_and_revalidated(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    players = [_player(config_entry_id="mass-living"), _workshop_player()]
    house = HouseConversation(monkeypatch, entities=players)
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Radio Bob", "uri": "library://radio/42"}]
    )
    house.say("Merke dir Radio Bob als meinen Rocksender.")
    house.user = "anna"
    foreign = house.say("Wohnzimmer.")
    assert "Soll ich" not in foreign.speech
    house.user = "admin"
    assert "Soll ich" in house.say("Wohnzimmer.").speech

    house.entities[0] = replace(house.entities[0], config_entry_id="mass-changed")
    refused = house.say("Ja.")

    assert "nicht mehr gültig" in refused.speech
    assert not (tmp_path / ".storage/homeintent_music_aliases.json").exists()


def test_alias_dialog_closes_when_an_offered_player_disappears(monkeypatch, tmp_path):
    from _testhaus import HouseConversation

    first = replace(_player(), friendly_name="Studio")
    second = replace(_workshop_player(), friendly_name="Studio")
    house = HouseConversation(monkeypatch, entities=[first, second])
    house.entity.hass.config.path = lambda *parts: str(tmp_path.joinpath(*parts))
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)

    assert not house.say("Merke dir Radio Bob auf Studio als meinen Rocksender.").calls
    house.entities.remove(first)
    answer = house.say("Studio")

    assert "wiederhole den Alias-Befehl" in answer.speech
    assert not answer.calls
    house.entities.append(first)
    assert not house.say("Werkstatt").calls


def test_media_alias_store_rejects_direct_urls(tmp_path):
    hass = _hass()
    hass.data = {}
    hass.config = SimpleNamespace(path=lambda *parts: str(tmp_path.joinpath(*parts)))
    hass.async_add_executor_job = lambda func, *args: asyncio.sleep(
        0, result=func(*args)
    )

    with pytest.raises(ValueError, match="sichere"):
        MediaAlias(
            "Unsicher", "owner", "mass-entry", "radio", "Unsafe",
            "https://example.invalid/stream", "2026-10-21T00:00:00+00:00",
        )


def test_existing_named_music_assistant_group_player_is_a_normal_target(
    monkeypatch
):
    from dataclasses import replace
    from _testhaus import HouseConversation

    group = replace(
        _player("media_player.ganzes_haus", area="Haus"),
        friendly_name="Ganzes Haus",
    )
    house = HouseConversation(monkeypatch, entities=[group])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "One", "uri": "library://track/1"}]
    )

    turn = house.say("Spiele den Titel One auf Ganzes Haus.")

    assert turn.calls[-1][:2] == ("music_assistant", "play_media")
    assert turn.calls[-1][2]["entity_id"] == "media_player.ganzes_haus"


@pytest.mark.parametrize(
    ("spoken_name", "search_variant", "library_name"),
    [
        ("eins live", "1 live", "1LIVE"),
        ("WDR zwei", "wdr 2", "WDR 2"),
    ],
)
def test_spoken_number_name_retries_with_a_bounded_numeric_variant(
    spoken_name, search_variant, library_name
):
    hass = _hass()
    hass.services.async_call.side_effect = [
        _response(),
        _response(radio=[{"name": library_name, "uri": "library://radio/number"}]),
        _response(),
    ]
    request = parse_media_request(
        f"Spiele {spoken_name} auf dem Wohnzimmer Lautsprecher."
    )

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is not None
    assert result.plan.data == {
        "media_id": "library://radio/number",
        "media_type": "radio",
        "enqueue": "replace",
    }
    assert hass.services.async_call.await_args_list[1].args[2]["name"] == search_variant


def test_numeric_name_equivalence_never_accepts_an_unsafe_uri():
    hass = _hass({
        "radio": [{"name": "1LIVE", "uri": "https://example.invalid/live"}],
    })
    request = parse_media_request("Spiele eins live im Wohnzimmer.")

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is None
    assert "keine sichere Media-ID" in result.spoken
    assert hass.services.async_call.await_count == 1


def test_radio_prefix_falls_back_to_a_typed_exact_station_search():
    hass = _hass()
    hass.services.async_call.side_effect = [
        _response(),
        _response(radio=[{"name": "ENERGY", "uri": "library://radio/energy"}]),
    ]
    request = parse_media_request(
        "Spiele Radio Energy auf dem Wohnzimmer Lautsprecher."
    )

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is not None
    assert result.plan.data["media_id"] == "library://radio/energy"
    calls = hass.services.async_call.await_args_list
    assert calls[0].args[2]["name"] == "Radio Energy"
    assert calls[0].args[2]["media_type"] == "radio"
    assert calls[1].args[2]["name"] == "Energy"
    assert calls[1].args[2]["media_type"] == "radio"


def test_radio_prefix_fallback_shares_the_request_timeout(monkeypatch):
    import homeintent.music_assistant as adapter

    hass = _hass()

    async def full_name_empty_then_block(_domain, _service, data, **_kwargs):
        if data["name"] == "Radio Energy":
            return _response()
        await asyncio.Event().wait()

    hass.services.async_call = AsyncMock(side_effect=full_name_empty_then_block)
    monkeypatch.setattr(adapter, "SEARCH_TIMEOUT_SECONDS", 0.01)
    request = parse_media_request("Spiele Radio Energy im Wohnzimmer.")

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is None
    assert "antwortet gerade nicht" in result.spoken
    assert hass.services.async_call.await_count == 2


@pytest.mark.parametrize("station", ["Bob", "Radio Bob", None])
@pytest.mark.parametrize("source", ["Radio Bob", "den Sender Radio Bob"])
def test_radio_prefix_ignores_non_radio_namesakes(station, source):
    hass = _hass(_response(
        tracks=[{"name": "Radio Bob", "uri": "library://track/bob"}],
        radio=[{"name": station, "uri": "library://radio/bob"}] if station else [],
    ))
    request = parse_media_request(
        f"Spiele {source} auf dem Wohnzimmer Lautsprecher."
    )

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    if station is None:
        assert result.plan is None
        assert 'Radiosender „Bob“ finde ich' in result.spoken
    else:
        assert result.plan is not None
        assert result.plan.data["media_id"] == "library://radio/bob"
        assert result.plan.data["media_type"] == "radio"
    names = ["Radio Bob"] if station == "Radio Bob" else ["Radio Bob", "Bob"]
    calls = hass.services.async_call.await_args_list
    assert [call.args[2]["name"] for call in calls] == names
    assert all(call.args[2]["media_type"] == "radio" for call in calls)


def test_duplicate_search_results_offer_every_media_type_once():
    hass = _hass({
        "artists": [
            {"name": "Energy", "uri": "library://artist/1"},
            {"name": "Energy", "uri": "library://artist/2"},
        ],
        "albums": [
            {"name": "Energy", "uri": "library://album/1"},
            {"name": "ENERGY", "uri": "library://album/2"},
            {"name": "Energy", "uri": "library://album/3"},
            {"name": "Energy", "uri": "library://album/4"},
        ],
        "radio": [{"name": "ENERGY", "uri": "library://radio/energy"}],
    })

    result = _resolve(
        hass,
        MediaRequest("play", ("energy",), text="Spiele Energy im Wohnzimmer."),
        [_player()],
        satellite_area_id="living",
    )

    assert result is not None and result.plan is None and result.question
    assert result.spoken == (
        "Ich finde „Energy“ als Künstler, Album oder Radiosender. Welche meinst du?"
    )
    assert result.pending is not None
    assert result.pending.media_types == ("artist", "album", "radio")


def test_full_radio_command_replaces_open_media_type_dialog(monkeypatch):
    from _testhaus import HouseConversation

    studio = replace(
        _player(),
        friendly_name="Studio-Lautsprecher",
        aliases=("Studiolautsprecher",),
    )
    house = HouseConversation(monkeypatch, entities=[studio])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        artists=[{"name": "Energy", "uri": "library://artist/1"}],
        albums=[{"name": "Energy", "uri": "library://album/1"}],
        radio=[{"name": "ENERGY", "uri": "library://radio/energy"}],
    )

    first = house.say("Spiele Energy auf dem Studiolautsprecher.")
    second = house.say("Spiele Radio Energy auf dem Studio-Lautsprecher.")

    assert "Radiosender" in first.speech
    assert second.calls[-1][:2] == ("music_assistant", "play_media")
    assert second.calls[-1][2]["media_id"] == "library://radio/energy"


@pytest.mark.parametrize(
    ("text", "media_id"),
    [
        ("Spiele eins live auf dem Studio-Lautsprecher.", "library://radio/1live"),
        ("Spiele WDR zwei auf dem Studio-Lautsprecher.", "library://radio/wdr2"),
        ("Spiele Radio Energy auf dem Studio-Lautsprecher.", "library://radio/energy"),
    ],
)
def test_screenshot_radio_phrases_execute_the_unique_ma_station(
    monkeypatch, text, media_id
):
    from _testhaus import HouseConversation

    studio = replace(
        _player(),
        friendly_name="Studio-Lautsprecher",
        aliases=("Studiolautsprecher",),
    )
    house = HouseConversation(monkeypatch, entities=[studio])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[
            {"name": "1LIVE", "uri": "library://radio/1live"},
            {"name": "WDR 2", "uri": "library://radio/wdr2"},
            {"name": "ENERGY", "uri": "library://radio/energy"},
        ]
    )

    turn = house.say(text)

    assert turn.calls[-1][:2] == ("music_assistant", "play_media")
    assert turn.calls[-1][2]["media_id"] == media_id
    assert turn.calls[-1][2]["entity_id"] == studio.entity_id


def test_new_transport_command_replaces_open_media_type_dialog(monkeypatch):
    from _testhaus import HouseConversation

    radio = replace(_player(state="playing"), friendly_name="Wohnzimmer Radio")
    house = HouseConversation(monkeypatch, entities=[radio])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        artists=[{"name": "Energy", "uri": "library://artist/1"}],
        radio=[{"name": "ENERGY", "uri": "library://radio/energy"}],
    )
    assert "Welche meinst du?" in house.say(
        "Spiele Energy auf dem Wohnzimmer Radio."
    ).speech

    stopped = house.say("Pausiere das Radio im Wohnzimmer.")

    assert stopped.calls[-1][:2] == ("media_player", "media_pause")


@pytest.mark.parametrize("second_uri", ["library://radio/one", "library://radio/two"])
def test_radio_number_spellings_check_all_matches_and_deduplicate(second_uri):
    hass = _hass()
    hass.services.async_call.side_effect = [
        _response(),
        _response(radio=[{"name": "1 Live", "uri": "library://radio/one"}]),
        _response(radio=[{"name": "1LIVE", "uri": second_uri}]),
    ]
    request = parse_media_request("Spiele den Sender eins live im Wohnzimmer.")

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    if second_uri == "library://radio/one":
        assert result.plan is not None
        assert result.plan.data["media_id"] == second_uri
    else:
        assert result.plan is None
        assert "mehrere Einträge" in result.spoken
    assert [call.args[2]["name"] for call in hass.services.async_call.await_args_list] == [
        "eins live", "1 live", "1live",
    ]


@pytest.mark.parametrize("invalid_first", [False, True])
@pytest.mark.parametrize("invalid_name", ["Radio Bob", "Radio Bobby"])
def test_radio_search_does_not_hide_invalid_exact_matches(invalid_first, invalid_name):
    valid = {"name": "Radio Bob", "uri": "library://radio/bob"}
    invalid = {"name": invalid_name, "uri": "https://example.invalid/live"}
    hass = _hass(_response(radio=[invalid, valid] if invalid_first else [valid, invalid]))
    request = parse_media_request("Spiele Radio Bob im Wohnzimmer.")

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    if invalid_name == valid["name"]:
        assert result.plan is None
        assert "keine sichere Media-ID" in result.spoken
    else:
        assert result.plan is not None
        assert result.plan.data["media_id"] == valid["uri"]
    assert hass.services.async_call.await_count == 1


@pytest.mark.parametrize("library_name", ["Radio 2 東京", "Radio 2 大阪", "Radio 2"])
def test_numeric_station_matching_preserves_non_ascii_letters(library_name):
    hass = _hass(_response(radio=[{"name": library_name, "uri": "library://radio/2"}]))
    request = parse_media_request(
        "Spiele den Sender Radio zwei 東京 im Wohnzimmer.", [_player()]
    )

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    if library_name == "Radio 2 東京":
        assert result.plan is not None
        assert result.plan.data["media_id"] == "library://radio/2"
    else:
        assert result.plan is None
        assert "finde ich" in result.spoken
    assert all("東京" in call.args[2]["name"] for call in hass.services.async_call.await_args_list)


@pytest.mark.parametrize(
    ("spoken", "library_name", "matches"),
    [
        ("WDR eins zwei", "WDR 12", False),
        ("WDR eins zwei", "WDR 1 2", True),
        ("Alpha Beta zwei", "AlphaBeta 2", False),
        ("eins live", "1LIVE", True),
    ],
)
def test_station_number_variants_preserve_word_boundaries(spoken, library_name, matches):
    hass = _hass(_response(radio=[{"name": library_name, "uri": "library://radio/number"}]))
    request = parse_media_request(f"Spiele den Sender {spoken} im Wohnzimmer.", [_player()])

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    assert (result.plan is not None) == matches
    if spoken == "WDR eins zwei":
        assert all("12" not in call.args[2]["name"] for call in hass.services.async_call.await_args_list)


@pytest.mark.parametrize(
    ("spoken", "library_name"),
    [("WDR 2", "WDR2"), ("1LIVE", "1 Live")],
)
def test_radio_digit_spelling_retries_the_other_word_boundary(spoken, library_name):
    hass = _hass()
    hass.services.async_call.side_effect = [
        _response(),
        _response(radio=[{"name": library_name, "uri": "library://radio/number"}]),
    ]
    request = parse_media_request(f"Spiele den Sender {spoken} im Wohnzimmer.", [_player()])

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is not None
    assert result.plan.data["media_id"] == "library://radio/number"
    assert [call.args[2]["name"].casefold() for call in hass.services.async_call.await_args_list] == [
        spoken.casefold(), library_name.casefold(),
    ]


@pytest.mark.parametrize(("radio_count", "track_count"), [(9, 0), (10, 0), (1, 10)])
def test_radio_search_does_not_choose_from_a_full_result_list(radio_count, track_count):
    hass = _hass(_response(
        radio=[
            {"name": "Radio Bob", "uri": "library://radio/bob"},
            *[
                {"name": f"Radio Bobby {index}", "uri": f"library://radio/{index}"}
                for index in range(radio_count - 1)
            ],
        ],
        tracks=[
            {"name": f"Track {index}", "uri": f"library://track/{index}"}
            for index in range(track_count)
        ],
    ))
    request = parse_media_request("Spiele Radio Bob im Wohnzimmer.", [_player()])

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    if radio_count == 10:
        assert result.plan is None
        assert "Treffergrenze" in result.spoken
    else:
        assert result.plan is not None
        assert result.plan.data["media_id"] == "library://radio/bob"
    assert hass.services.async_call.await_count == 1


@pytest.mark.parametrize(
    ("source", "expected_queries"),
    [
        ("den Sender N-JOY", ["N-JOY"]),
        ("Radio N-JOY", ["Radio N-JOY", "N-JOY"]),
    ],
)
def test_radio_search_preserves_punctuation_inside_the_sender_name(source, expected_queries):
    hass = _hass()

    async def exact_search(_domain, _service, data, **_kwargs):
        if data["name"] == "N-JOY":
            return _response(radio=[{"name": "N-JOY", "uri": "library://radio/njoy"}])
        return _response()

    hass.services.async_call.side_effect = exact_search
    request = parse_media_request(f"Spiele {source} im Wohnzimmer.", [_player()])

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None and result.plan is not None
    assert result.plan.data["media_id"] == "library://radio/njoy"
    assert [call.args[2]["name"] for call in hass.services.async_call.await_args_list] == expected_queries


@pytest.mark.parametrize(
    ("reply", "matches"),
    [
        ("Den Sender im Wohnzimmer", True),
        ("Den Sender im Erdgeschoss", True),
        ("Den Sender in der Küche", False),
        ("Den Sender auf Küchenbox", False),
        ("Den Sender im Obergeschoss", False),
    ],
)
def test_media_type_reply_respects_the_original_player(monkeypatch, reply, matches):
    from _testhaus import HouseConversation

    living = replace(_player(), floor_id="ground", floor_name="Erdgeschoss", floor_level=0)
    kitchen = replace(
        _player("media_player.kueche", area="Küche"),
        friendly_name="Küchenbox", area_id="kitchen",
        floor_id="upper", floor_name="Obergeschoss", floor_level=1,
    )
    house = HouseConversation(monkeypatch, entities=[living, kitchen])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "Energy", "uri": "library://track/energy"}],
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    first = house.say("Spiele Energy im Wohnzimmer.")
    second = house.say(reply)

    assert "Welche meinst du?" in first.speech
    if matches:
        assert second.calls[-1][:2] == ("music_assistant", "play_media")
        assert second.calls[-1][2]["entity_id"] == "media_player.wohnzimmer"
        assert second.calls[-1][2]["media_id"] == "library://radio/energy"
    else:
        assert not second.calls
        assert "Lautsprecher" in second.speech


@pytest.mark.parametrize(
    ("reply", "selects_radio"),
    [("Auf Titel Box", False), ("Den Sender auf Titel Box", True)],
)
def test_media_type_reply_ignores_type_words_in_player_name(monkeypatch, reply, selects_radio):
    from _testhaus import HouseConversation

    player = replace(_player(), friendly_name="Titel Box")
    house = HouseConversation(monkeypatch, entities=[player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "Energy", "uri": "library://track/energy"}],
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    first = house.say("Spiele Energy auf Titel Box")
    second = house.say(reply)

    assert "Welche meinst du?" in first.speech
    if selects_radio:
        assert second.calls[-1][:2] == ("music_assistant", "play_media")
        assert second.calls[-1][2]["media_id"] == "library://radio/energy"
    else:
        assert not second.calls
        assert "Medientyp" in second.speech


@pytest.mark.parametrize("reply", ["Den Titel", "Titel Radio", "Radio Titel"])
def test_media_type_reply_does_not_ignore_an_unoffered_type(monkeypatch, reply):
    from _testhaus import HouseConversation

    house = HouseConversation(monkeypatch, entities=[_player()])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        artists=[{"name": "Energy", "uri": "library://artist/energy"}],
        tracks=[{"name": "Energy", "uri": "library://track/energy"}],
    )

    first = house.say("Spiele Energy im Wohnzimmer")
    second = house.say(reply)

    assert "Welche meinst du?" in first.speech
    if reply == "Den Titel":
        assert second.calls[-1][:2] == ("music_assistant", "play_media")
        assert second.calls[-1][2]["media_id"] == "library://track/energy"
    else:
        assert not second.calls
        assert "Medientyp" in second.speech


@pytest.mark.parametrize("changes_instance", [False, True])
@pytest.mark.parametrize("stage", ["media_type", "player"])
def test_radio_reply_keeps_original_music_assistant_instance(monkeypatch, changes_instance, stage):
    from _testhaus import HouseConversation

    player = _player()
    house = HouseConversation(monkeypatch, entities=[player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "Energy", "uri": "library://track/energy"}],
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    if stage == "media_type":
        assert "Welche meinst du?" in house.say("Spiele Energy im Wohnzimmer").speech
        reply = "Den Sender"
    else:
        assert "Welches Gerät" in house.say("Spiele den Sender Energy").speech
        reply = "Im Wohnzimmer"
    if changes_instance:
        house.entities[0] = replace(player, config_entry_id="other-instance")

    second = house.say(reply)
    if changes_instance:
        assert not second.calls
        assert "Music-Assistant-Instanz" in second.speech
    else:
        assert second.calls[0][2]["config_entry_id"] == player.config_entry_id
        assert second.calls[-1][:2] == ("music_assistant", "play_media")
        assert second.calls[-1][2]["media_id"] == "library://radio/energy"


def test_media_type_dialog_expires_when_original_player_disappears(monkeypatch):
    from _testhaus import HouseConversation

    player = _player()
    other = replace(
        _player("media_player.kueche", area="Küche"),
        area_id="kitchen", friendly_name="Küchenbox",
    )
    house = HouseConversation(monkeypatch, entities=[player, other])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        tracks=[{"name": "Energy", "uri": "library://track/energy"}],
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    assert "Welche meinst du?" in house.say("Spiele Energy im Wohnzimmer").speech
    house.entities.remove(player)
    missing = house.say("Den Sender")

    assert not missing.calls
    assert "Lautsprecher" in missing.speech
    assert "erneut" in missing.speech

    house.entities.append(player)
    assert not house.say("Den Sender").calls


def test_player_clarification_closes_when_all_offered_players_disappear(monkeypatch):
    from _testhaus import HouseConversation

    player = _player()
    other = replace(
        _player("media_player.kueche", area="Küche"),
        area_id="kitchen", friendly_name="Küchenbox",
    )
    house = HouseConversation(monkeypatch, entities=[player, other])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    assert "Welches Gerät" in house.say("Spiele den Sender Energy").speech
    replacement = replace(other, entity_id="media_player.neue_kuechenbox")
    house.entities[:] = [replacement]
    missing = house.say("Spiel es in der Küche")

    assert not missing.calls
    assert "angebotenen Lautsprecher" in missing.speech
    assert "erneut" in missing.speech

    house.entities[:] = [player, other]
    assert not house.say("Im Wohnzimmer").calls


@pytest.mark.parametrize("change", ["none", "removed", "instance"])
def test_player_clarification_does_not_choose_a_surviving_namesake(monkeypatch, change):
    from _testhaus import HouseConversation

    living = replace(_player(), friendly_name="Nord-Box")
    kitchen = replace(
        _player("media_player.kueche", area="Küche"),
        area_id="kitchen", friendly_name="Nord-Box",
    )
    house = HouseConversation(monkeypatch, entities=[living, kitchen])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    assert "Welches Gerät" in house.say("Spiele den Sender Energy auf Nord Box").speech
    if change == "removed":
        house.entities.remove(living)
    elif change == "instance":
        house.entities[0] = replace(living, config_entry_id="other-instance")

    reply = "In der Küche" if change == "instance" else "Auf Nord Box"
    ambiguous = house.say(reply)
    assert not ambiguous.calls
    if change != "none":
        assert "erneut" in ambiguous.speech
        house.entities[:] = [living, kitchen]
        assert not house.say("In der Küche").calls
    else:
        selected = house.say("In der Küche")
        assert selected.calls[-1][:2] == ("music_assistant", "play_media")
        assert selected.calls[-1][2]["entity_id"] == kitchen.entity_id


@pytest.mark.parametrize("reply", ["Auf Nord Box in der Küche", "In der Küche"])
@pytest.mark.parametrize("new_player_area", ["kitchen", "study"])
def test_player_clarification_accounts_for_a_new_namesake(monkeypatch, new_player_area, reply):
    from _testhaus import HouseConversation

    living = replace(_player(), friendly_name="Nord-Box")
    kitchen = replace(
        _player("media_player.kueche", area="Küche"),
        area_id="kitchen", friendly_name="Nord-Box",
    )
    house = HouseConversation(monkeypatch, entities=[living, kitchen])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    assert "Welches Gerät" in house.say("Spiele den Sender Energy auf Nord Box").speech
    house.entities.append(replace(
        kitchen, entity_id="media_player.neu", area_id=new_player_area,
        area_name="Küche" if new_player_area == "kitchen" else "Arbeitszimmer",
    ))
    selected = house.say(reply)

    if new_player_area == "kitchen":
        assert "nicht eindeutig" in selected.speech
        assert not selected.calls
    else:
        assert selected.calls[-1][:2] == ("music_assistant", "play_media")
        assert selected.calls[-1][2]["entity_id"] == kitchen.entity_id


@pytest.mark.parametrize("has_available_player", [False, True])
def test_room_selection_keeps_unavailable_music_assistant_players(has_available_player):
    hass = _hass(_response(radio=[{"name": "Bob", "uri": "library://radio/bob"}]))
    offline = _player(state="unavailable")
    players = [offline]
    if has_available_player:
        players.append(replace(_player("media_player.second"), friendly_name="Zweite Box"))
    request = parse_media_request("Spiele den Sender Bob im Wohnzimmer.", players)

    result = _resolve(hass, request, players, satellite_area_id=None)

    assert result is not None and result.plan is None
    if has_available_player:
        assert result.pending is not None and result.question
        assert {entity_id for entity_id, _ in result.pending.player_options} == {
            player.entity_id for player in players
        }
    else:
        assert "nicht verfügbar" in result.spoken
    hass.services.async_call.assert_not_awaited()


@pytest.mark.parametrize("bad_entry", [None, {"uri": "library://radio/other"}, {"name": " "}])
@pytest.mark.parametrize("bucket", ["radio", "tracks"])
def test_radio_search_requires_usable_names_in_relevant_results(bad_entry, bucket):
    response = _response(radio=[{"name": "Bob", "uri": "library://radio/bob"}])
    response[bucket].append(bad_entry)
    hass = _hass(response)
    request = parse_media_request("Spiele den Sender Bob im Wohnzimmer.")

    result = _resolve(hass, request, [_player()], satellite_area_id="living")

    assert result is not None
    if bucket == "radio":
        assert result.plan is None
        assert "keine gültige Suchantwort" in result.spoken
    else:
        assert result.plan is not None
        assert result.plan.data["media_id"] == "library://radio/bob"
    assert hass.services.async_call.await_count == 1
