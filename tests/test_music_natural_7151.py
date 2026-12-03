"""Natural, compositional radio playback regressions for 7.15.x.

These are not production sentence templates.  The matrix varies action,
source spelling and word order while asserting the same typed PLAY meaning;
the runtime still grounds the exact station and exactly one MA player before
the first write.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

import _ha_stub

_ha_stub.install()

from _testhaus import HouseConversation  # noqa: E402
from homeintent.media import parse_media_request  # noqa: E402
from homeintent.media_coverage import analyse_media_coverage  # noqa: E402
from test_music_assistant_710 import _player, _response  # noqa: E402


def _studio_player(**changes):
    values = {
        "entity_id": "media_player.ma_studio",
        "friendly_name": "Studio-Lautsprecher",
        "aliases": ("Studiolautsprecher",),
        "area_id": "polraum",
        "area_name": "Polraum",
        **changes,
    }
    return replace(_player(), **values)


@pytest.mark.parametrize(
    ("text", "source"),
    [
        ("Spiele eins live im Polraum", ("eins", "live")),
        ("Spiele 1live im Polraum", ("1live",)),
        ("Spiele wdr2 im Polraum", ("wdr2",)),
        ("Spiele 1live über den Studio Lautsprecher", ("1live",)),
        ("Mach Radio Energy im Polraum an", ("radio", "energy")),
        ("Ich möchte im Polraum 1Live hören", ("1live",)),
        ("Lass im Polraum Radio Energy laufen", ("radio", "energy")),
        ("Auf dem Studio-Lautsprecher bitte WDR zwei", ("wdr", "zwei")),
        ("Kannst du dort Eins Live abspielen?", ("eins", "live")),
        ("Wechsel auf WDR zwei", ("wdr", "zwei")),
    ],
)
def test_natural_radio_word_orders_have_one_complete_typed_meaning(text, source):
    player = _studio_player()

    request = parse_media_request(text, [player])

    assert request is not None
    assert request.op == "play"
    assert request.source_words == source
    coverage = analyse_media_coverage(text, [player], request)
    assert coverage.complete, (coverage.residue, coverage.coordinations, coverage.conflicts)


@pytest.mark.parametrize(
    ("text", "media_id"),
    [
        ("Spiele 1live im Polraum", "library://radio/1live"),
        ("Spiele wdr2 im Polraum", "library://radio/wdr2"),
        ("Mach Radio Energy im Polraum an", "library://radio/energy"),
        ("Ich möchte im Polraum 1Live hören", "library://radio/1live"),
        ("Lass im Polraum Radio Energy laufen", "library://radio/energy"),
        ("Kannst du dort Eins Live abspielen?", "library://radio/1live"),
    ],
)
def test_natural_radio_commands_search_then_play_exact_station(monkeypatch, text, media_id):
    player = _studio_player()
    house = HouseConversation(monkeypatch, entities=[player], area="polraum")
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
    assert turn.calls[-1][2]["entity_id"] == player.entity_id


@pytest.mark.parametrize("state", ["idle", "unavailable"])
def test_explicit_native_sonos_name_links_to_unique_ma_player_in_same_area(monkeypatch, state):
    native = _studio_player(
        entity_id="media_player.sonos_studio",
        integration="sonos",
        config_entry_id=None,
    )
    ma_player = _studio_player(
        friendly_name="Studio via Music Assistant",
        state=state,
        aliases=(),
    )
    house = HouseConversation(monkeypatch, entities=[native, ma_player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "1LIVE", "uri": "library://radio/1live"}]
    )

    turn = house.say("Spiele 1live über den Studio-Lautsprecher")

    if state == "unavailable":
        assert "nicht verfügbar" in turn.speech
        assert not turn.calls
    else:
        assert turn.calls[-1][:2] == ("music_assistant", "play_media")
        assert turn.calls[-1][2]["entity_id"] == ma_player.entity_id


@pytest.mark.parametrize("target", ["Kompaktbox", "Kleine Box"])
def test_native_player_does_not_redirect_radio_to_an_unrelated_room_player(monkeypatch, target):
    native = _studio_player(
        entity_id="media_player.studio_tv",
        integration="androidtv",
        config_entry_id=None,
    )
    ma_player = _studio_player(friendly_name="Kompaktbox", aliases=("Kleine Box",))
    house = HouseConversation(monkeypatch, entities=[native, ma_player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "1LIVE", "uri": "library://radio/1live"}]
    )

    turn = house.say("Spiele den Sender 1live auf Studio-Lautsprecher")

    assert not turn.calls
    assert "kein eindeutig erkannter Music-Assistant-Player" in turn.speech
    assert "Namen oder Alias des Music-Assistant-Players in Home Assistant" in turn.speech

    retry = house.say(f"Spiele den Sender 1live auf {target}")
    assert retry.calls[-1][:2] == ("music_assistant", "play_media")
    assert retry.calls[-1][2]["entity_id"] == ma_player.entity_id


@pytest.mark.parametrize(
    "text",
    [
        "Spiele 1live auf Studio",
        "Spiele 1live auf dem Studio Lautsprecher",
        "Spiele Radio 1live auf dem Studio Lautsprecher",
    ],
)
def test_registry_name_plus_media_genus_is_one_player_phrase(monkeypatch, text):
    """``Studio`` + ``Lautsprecher`` qualifies one target, not two.

    A common HA setup names the native Sonos entity only after its room and
    lets the spoken device noun supply the type.  The natural compound must
    retain the exact same target evidence as the bare registry name and then
    link to the unique MA player in that area.
    """
    native = _studio_player(
        entity_id="media_player.sonos_studio",
        friendly_name="Studio",
        aliases=(),
        integration="sonos",
        config_entry_id=None,
    )
    ma_player = _studio_player(
        friendly_name="Studio via Music Assistant",
        aliases=(),
    )
    request = parse_media_request(text, [native, ma_player])

    assert request is not None and request.source_words in {
        ("1live",),
        ("radio", "1live"),
    }
    coverage = analyse_media_coverage(text, [native, ma_player], request)
    assert coverage.complete, (coverage.residue, coverage.conflicts)

    house = HouseConversation(monkeypatch, entities=[native, ma_player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "1LIVE", "uri": "library://radio/1live"}]
    )

    turn = house.say(text)

    assert turn.calls[-1][:2] == ("music_assistant", "play_media")
    assert turn.calls[-1][2]["media_id"] == "library://radio/1live"
    assert turn.calls[-1][2]["entity_id"] == ma_player.entity_id


def test_registry_name_plus_genus_never_merges_a_second_registry_target():
    studio = _studio_player(friendly_name="Studio", aliases=())
    kitchen = _studio_player(
        entity_id="media_player.ma_kueche",
        friendly_name="Küche",
        aliases=(),
        area_id="kueche",
        area_name="Küche",
    )
    text = "Spiele 1live auf Studio Küche Lautsprecher"
    request = parse_media_request(text, [studio, kitchen])

    assert request is not None
    coverage = analyse_media_coverage(text, [studio, kitchen], request)

    assert not coverage.complete
    assert coverage.conflicts == ("target",)


@pytest.mark.parametrize("second_state", ["idle", "unavailable", "unknown"])
def test_native_sonos_mapping_never_guesses_between_two_ma_players(monkeypatch, second_state):
    native = _studio_player(
        entity_id="media_player.sonos_studio",
        integration="sonos",
        config_entry_id=None,
    )
    first = _studio_player(friendly_name="MA Studio links", aliases=())
    second = _studio_player(
        entity_id="media_player.ma_studio_rechts",
        friendly_name="MA Studio rechts",
        state=second_state,
        aliases=(),
    )
    house = HouseConversation(monkeypatch, entities=[native, first, second])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)

    turn = house.say("Spiele 1live über den Studio-Lautsprecher")

    assert "mehrere Music-Assistant-Player" in turn.speech
    assert not turn.calls


def test_unknown_location_tail_is_residue_and_never_part_of_station_name():
    player = _studio_player()
    text = "Spiele 1live im Quirlomat"

    request = parse_media_request(text, [player])

    assert request is not None and request.source_words == ("1live",)
    coverage = analyse_media_coverage(text, [player], request)
    assert not coverage.complete
    assert coverage.residue == ("im", "Quirlomat")


def test_second_clause_is_never_swallowed_by_free_text_station_name():
    player = _studio_player()
    text = "Spiele 1live im Polraum und schalte danach das Licht aus"

    request = parse_media_request(text, [player])

    assert request is not None and request.source_words == ("1live",)
    coverage = analyse_media_coverage(text, [player], request)
    assert not coverage.complete
    assert coverage.coordinations


@pytest.mark.parametrize(
    "text",
    [
        "Bitte auf dem Studio-Lautsprecher weiterspielen",
        "Wäre es möglich, auf dem Studio-Lautsprecher weiterzuspielen?",
        "Sorge bitte dafür, dass der Studio-Lautsprecher weiterspielt",
    ],
)
def test_resume_morphology_is_never_mistaken_for_a_library_source(text):
    assert parse_media_request(text, [_studio_player()]) is None


@pytest.mark.parametrize(
    "text",
    [
        "Dreh das Radio im Polraum runter",
        "Drehe den Studio-Lautsprecher hoch",
    ],
)
def test_colloquial_volume_particles_are_not_library_sources(text):
    assert parse_media_request(text, [_studio_player()]) is None


@pytest.mark.parametrize(
    "text",
    [
        "Spiele den Sender WDR zwei auf Studiobox",
        "Spiele den Sender WDR zwei auf Nord Box",
        "Spiele den Sender WDR zwei auf Nord-Box",
        "Starte den Sender WDR zwei auf der Nord-Box",
        "Spiel bitte den Sender WDR zwei auf der Nord Box",
        "Auf der Nord-Box bitte WDR zwei",
    ],
)
def test_radio_uses_exact_speaker_name_or_alias(monkeypatch, text):
    target = _studio_player(friendly_name="Studiobox", aliases=("Nord-Box",))
    other = _studio_player(
        entity_id="media_player.ma_other",
        friendly_name="Studio",
        aliases=("Nord",),
    )
    house = HouseConversation(monkeypatch, entities=[other, target])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "WDR 2", "uri": "library://radio/wdr2"}]
    )

    turn = house.say(text)

    assert turn.calls, turn.speech
    assert turn.calls[-1][:2] == ("music_assistant", "play_media"), turn.speech
    assert turn.calls[-1][2]["media_id"] == "library://radio/wdr2"
    assert turn.calls[-1][2]["entity_id"] == target.entity_id


@pytest.mark.parametrize(
    ("spoken_name", "target_state", "other_alias", "expected_speech"),
    [
        ("Nord Box", "unavailable", "Nord", "nicht verfügbar"),
        ("Nord Box", "idle", "Nord Box", "Welches Gerät meinst du"),
    ],
)
def test_unresolved_speaker_never_starts_another_player(
    monkeypatch, spoken_name, target_state, other_alias, expected_speech
):
    target = _studio_player(friendly_name="Studiobox", aliases=("Nord-Box",), state=target_state)
    other = _studio_player(
        entity_id="media_player.ma_other", friendly_name="Studio", aliases=(other_alias,)
    )
    house = HouseConversation(monkeypatch, entities=[other, target], area="polraum")
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)

    turn = house.say(f"Spiele den Sender WDR zwei auf {spoken_name}")

    assert expected_speech.casefold() in turn.speech.casefold()
    assert not turn.calls


@pytest.mark.parametrize(
    ("text", "destination"),
    [
        ("Spiele den Sender WDR zwei auf West Box", "auf West Box"),
        ("Spiele Radio Energy über die Nord-Box", "über die Nord-Box"),
        ("Spiele eins live im Quirlomat", "im Quirlomat"),
    ],
)
def test_unknown_radio_destination_is_reported_without_search(monkeypatch, text, destination):
    house = HouseConversation(monkeypatch, entities=[_studio_player()], area="polraum")
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)

    turn = house.say(text)

    assert f"Zielangabe „{destination}“" in turn.speech
    assert "Lautsprecher oder Raum" in turn.speech
    assert not turn.calls


@pytest.mark.parametrize(
    "text",
    [
        "Spiele 1live auf West Box und pausiere im Polraum",
        "Spiele 1live morgen auf West Box",
    ],
)
def test_destination_error_does_not_replace_compound_or_temporal_handling(monkeypatch, text):
    house = HouseConversation(monkeypatch, entities=[_studio_player()], area="polraum")

    turn = house.say(text)

    assert "Zielangabe" not in turn.speech
    assert not turn.calls


@pytest.mark.parametrize("reply", ["Auf Nord Box im Polraum", "Spiel es im Polraum"])
def test_radio_dialog_disambiguates_shared_alias_by_room(monkeypatch, reply):
    studio = _studio_player(friendly_name="Nord-Box", aliases=())
    kitchen = _studio_player(
        entity_id="media_player.ma_kueche",
        friendly_name="Nord-Box",
        aliases=(),
        area_id="kueche",
        area_name="Küche",
    )
    house = HouseConversation(monkeypatch, entities=[studio, kitchen])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "WDR 2", "uri": "library://radio/wdr2"}]
    )

    first = house.say("Spiele den Sender WDR zwei auf Nord Box")
    still_ambiguous = house.say("Auf Nord Box")
    selected = house.say(reply)

    assert "Nord-Box (Polraum)" in first.speech
    assert "Nord-Box (Küche)" in first.speech
    assert not first.calls
    assert not still_ambiguous.calls
    searches = selected.calls[:-1]
    assert all((domain, service) == ("music_assistant", "search") for domain, service, _ in searches)
    assert [data["name"].casefold() for _, _, data in searches] == ["wdr zwei", "wdr 2", "wdr2"]
    assert selected.calls[-1][:2] == ("music_assistant", "play_media")
    assert selected.calls[-1][2]["entity_id"] == studio.entity_id
    assert selected.calls[-1][2]["media_id"] == "library://radio/wdr2"

    house.say("Spiele den Sender WDR zwei auf Nord Box")
    conflicting_rooms = house.say("Auf Nord Box im Polraum in der Küche")
    assert not conflicting_rooms.calls
    assert "Der offene Entwurf wurde verworfen" in conflicting_rooms.speech
    assert not house.say(reply).calls


@pytest.mark.parametrize("unavailable_state", ["unavailable", "unknown"])
@pytest.mark.parametrize("kitchen_state", ["idle", "unavailable"])
def test_radio_does_not_replace_an_unavailable_namesake(monkeypatch, unavailable_state, kitchen_state):
    studio = _studio_player(friendly_name="Nord-Box", aliases=(), state=unavailable_state)
    kitchen = _studio_player(
        entity_id="media_player.ma_kueche",
        friendly_name="Nord-Box",
        aliases=(),
        area_id="kueche",
        area_name="Küche",
        state=kitchen_state,
    )
    house = HouseConversation(monkeypatch, entities=[studio, kitchen])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "WDR 2", "uri": "library://radio/wdr2"}]
    )

    ambiguous = house.say("Spiele den Sender WDR 2 auf Nord Box")
    unavailable = house.say("Spiel es im Polraum")
    kitchen_turn = house.say("Spiele den Sender WDR 2 auf Nord Box in der Küche")

    assert not ambiguous.calls
    assert "Nord-Box (Polraum)" in ambiguous.speech
    assert "Nord-Box (Küche)" in ambiguous.speech
    assert not unavailable.calls
    assert "nicht verfügbar" in unavailable.speech
    if kitchen_state == "unavailable":
        assert "nicht verfügbar" in kitchen_turn.speech
        assert not kitchen_turn.calls
    else:
        assert kitchen_turn.calls[-1][:2] == ("music_assistant", "play_media")
        assert kitchen_turn.calls[-1][2]["entity_id"] == kitchen.entity_id


@pytest.mark.parametrize(
    ("source", "expected_queries"),
    [
        ("den Sender N-JOY", ["N-JOY"]),
        ("Radio N-JOY", ["Radio N-JOY", "N-JOY"]),
    ],
)
def test_radio_player_clarification_keeps_sender_punctuation(monkeypatch, source, expected_queries):
    player = _studio_player()
    house = HouseConversation(monkeypatch, entities=[player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "N-JOY", "uri": "library://radio/njoy"}]
    )

    first = house.say(f"Spiele {source}")
    selected = house.say("Spiel es im Polraum")

    assert "Welches Gerät" in first.speech
    assert not first.calls
    assert [
        data["name"]
        for domain, service, data in selected.calls
        if (domain, service) == ("music_assistant", "search")
    ] == expected_queries
    assert selected.calls[-1][:2] == ("music_assistant", "play_media")
    assert selected.calls[-1][2]["media_id"] == "library://radio/njoy"
    assert selected.calls[-1][2]["entity_id"] == player.entity_id


@pytest.mark.parametrize(
    ("source", "speaker", "media_type", "library_only"),
    [
        ("WDR zwei", "Sender Box", None, False),
        ("den Sender WDR zwei", "Titel Box", "radio", False),
        ("den Sender WDR zwei", "Favorit Box", "radio", False),
        ("meinen gespeicherten Sender WDR zwei", "Titel Box", "radio", True),
    ],
)
def test_radio_source_options_do_not_leak_from_speaker_names(
    monkeypatch, source, speaker, media_type, library_only,
):
    player = _studio_player(friendly_name=speaker, aliases=())
    house = HouseConversation(monkeypatch, entities=[player])
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "WDR 2", "uri": "library://radio/wdr2"}]
    )

    turn = house.say(f"Spiele {source} auf {speaker}")

    assert turn.calls, turn.speech
    assert turn.calls[0][:2] == ("music_assistant", "search")
    assert turn.calls[0][2]["name"] == "WDR zwei"
    assert turn.calls[0][2].get("media_type") == media_type
    assert turn.calls[0][2]["library_only"] is library_only
    assert turn.calls[-1][:2] == ("music_assistant", "play_media")
    assert turn.calls[-1][2]["entity_id"] == player.entity_id


@pytest.mark.parametrize("namesake", [False, True])
@pytest.mark.parametrize("source", ["den Sender Energy", "Radio Energy", "bitte Radio Energy", "doch mal Radio Energy", "das Radio Energy"])
def test_explicit_station_name_is_not_treated_as_a_speaker(monkeypatch, namesake, source):
    studio = _studio_player()
    entities = [studio]
    if namesake:
        entities.append(_studio_player(
            entity_id="media_player.energy", friendly_name="Energy", aliases=(),
        ))
    house = HouseConversation(monkeypatch, entities=entities)
    house.entity.hass.services.async_register("music_assistant", "search", lambda call: None)
    house.entity.hass.services.async_register("music_assistant", "play_media", lambda call: None)
    house.entity.hass.services.async_call.return_value = _response(
        radio=[{"name": "Energy", "uri": "library://radio/energy"}],
    )

    turn = house.say(f"Spiele {source} auf dem Studiolautsprecher")

    assert turn.calls, turn.speech
    assert turn.calls[-2][2]["name"] == "Energy"
    assert turn.calls[-1][:2] == ("music_assistant", "play_media")
    assert turn.calls[-1][2]["entity_id"] == studio.entity_id
