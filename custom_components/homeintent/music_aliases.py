"""Confirmed, user-owned aliases for exact Music Assistant library items."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

from homeassistant.core import Context, HomeAssistant
from homeassistant.util.file import write_utf8_file_atomic

from .entities import EntitySnapshot, normalize_for_compare
from .media import MediaRequest, resolve_media_player
from .music_assistant import (
    DOMAIN,
    MusicAssistantItem,
    MusicAssistantPlan,
    MusicAssistantResolution,
    async_search_exact_music_assistant,
    is_safe_music_assistant_media_id,
)
from .storage_paths import storage_paths_for_hass

MEDIA_ALIAS_FILENAME = ".storage/homeintent_music_aliases.json"
MEDIA_ALIAS_SCHEMA_VERSION = 1
MEDIA_ALIAS_LOCK_KEY = "homeintent_music_alias_lock"


@dataclass(frozen=True)
class MediaAlias:
    """One exact, non-URL MA item owned by an authenticated HA user."""

    alias: str
    owner_user_id: str
    config_entry_id: str
    media_type: str
    canonical_name: str
    media_id: str
    created_at: str
    schema_version: int = MEDIA_ALIAS_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.owner_user_id or not self.config_entry_id:
            raise ValueError("Ein Medienalias benötigt einen eindeutigen Besitzer und MA-Eintrag")
        if not (2 <= len(self.alias.strip()) <= 80):
            raise ValueError("Der Medienalias muss zwischen 2 und 80 Zeichen lang sein")
        if not is_safe_music_assistant_media_id(self.media_id):
            raise ValueError("Der Medienalias enthält keine sichere Music-Assistant-ID")


@dataclass(frozen=True)
class MediaAliasRequest:
    """Typed alias-management meaning before any lookup or write."""

    operation: str  # create | delete
    alias: str
    canonical_query: str | None = None
    media_type: str | None = None
    instance_hint: str | None = None


@dataclass(frozen=True)
class PendingMediaAlias:
    """A fully grounded alias mutation awaiting yes/no confirmation."""

    operation: str
    alias: MediaAlias
    player_entity_id: str | None = None


@dataclass(frozen=True)
class MusicAssistantInstanceCandidate:
    """One explicitly selectable player and its authoritative MA instance."""

    player_entity_id: str
    player_name: str
    area_id: str | None
    area_name: str | None
    config_entry_id: str


@dataclass(frozen=True)
class PendingMediaAliasInstanceSelection:
    """Alias request waiting for a user-owned MA player/instance choice."""

    request: MediaAliasRequest
    requesting_user_id: str
    candidates: tuple[MusicAssistantInstanceCandidate, ...]


@dataclass(frozen=True)
class MusicAssistantInstanceResolution:
    config_entry_id: str | None
    player_entity_id: str | None
    candidates: tuple[MusicAssistantInstanceCandidate, ...] = ()


_TYPE_PREFIXES = {
    "radio": frozenset({"radio", "radiosender", "sender", "radiostation"}),
    "playlist": frozenset({"playlist", "playliste", "wiedergabeliste"}),
    "album": frozenset({"album"}),
    "track": frozenset({"titel", "song", "track", "lied"}),
    "artist": frozenset({"kuenstler", "interpret"}),
}
_POSSESSIVES = frozenset({"mein", "meine", "meinen"})

_QUOTE_ENDS = {'"': '"', "„": "“", "“": "”", "»": "«", "«": "»"}


def _surface_words(text: str) -> tuple[tuple[str, ...], set[int]]:
    """Keep quoted words available for literal names but mark their positions."""
    cleaned = text.strip().rstrip(".!?").strip()
    words: list[str] = []
    quoted: set[int] = set()
    closing_quote = ""
    quote_start = 0
    for token in cleaned.split():
        if not closing_quote:
            closing_quote = _QUOTE_ENDS.get(token[0], "")
            if closing_quote:
                quote_start = len(words)
                token = token[1:]
        if closing_quote:
            word = token.removesuffix(closing_quote)
            if word:
                quoted.add(len(words))
                words.append(word)
            if token.endswith(closing_quote):
                if len(words) == quote_start:
                    return (), set()
                closing_quote = ""
        else:
            word = token.strip(" \"'„“")
            if word:
                words.append(word)
    return ((), set()) if closing_quote else (tuple(words), quoted)


def _media_types_in(words: Sequence[str]) -> set[str]:
    """Collect the distinct media types explicitly named in the alias."""
    canonical = {normalize_for_compare(word) for word in words}
    return {
        media_type
        for media_type, markers in _TYPE_PREFIXES.items()
        if canonical & markers
    }


def parse_media_alias_request(text: str) -> MediaAliasRequest | None:
    """Recognize only explicit create/delete language; never fuzzy teaching."""
    words, quoted = _surface_words(text)
    canonical = tuple(normalize_for_compare(word) for word in words)
    if not words:
        return None
    if canonical[0] in {"vergiss", "loesche"}:
        index = 1
        if index < len(words) and canonical[index] == "den":
            index += 1
        if index < len(words) and canonical[index] in {"medienalias", "mediaalias", "media-alias"}:
            index += 1
        elif canonical[index:index + 2] == ("media", "alias"):
            index += 2
        else:
            return None
        alias = " ".join(words[index:])
        return MediaAliasRequest("delete", alias) if 2 <= len(alias) <= 80 else None
    if canonical[:2] == ("merke", "dir"):
        start = 2
    elif canonical[0] == "speichere":
        start = 1
    else:
        return None
    separators = [
        index for index in range(start, len(words))
        if canonical[index] == "als" and index not in quoted
    ]
    if len(separators) != 1:
        return None
    separator = separators[0]
    item_words = list(words[start:separator])
    if not item_words:
        return None
    instance_hint = None
    item_canonical = [normalize_for_compare(word) for word in item_words]
    scope_indexes = [
        index for index, word in enumerate(item_canonical)
        if word in {"fuer", "auf", "im"}
        and (index >= 2 or (index == 1 and start in quoted))
        and start + index not in quoted
    ]
    if scope_indexes:
        scope = scope_indexes[-1]
        instance_hint = " ".join(item_words[scope + 1:]).strip()
        if not instance_hint:
            return None
        item_words = item_words[:scope]
    alias_start = separator + 1
    if (
        alias_start < len(words)
        and alias_start not in quoted
        and canonical[alias_start] in _POSSESSIVES
    ):
        alias_start += 1
    alias_words = words[alias_start:]
    item = " ".join(item_words)
    alias = " ".join(alias_words)
    if not (2 <= len(alias) <= 80) or normalize_for_compare(item) == normalize_for_compare(alias):
        return None
    item_type = None
    if start not in quoted:
        item_head = normalize_for_compare(item_words[0])
        item_type = next(
            (candidate for candidate, prefixes in _TYPE_PREFIXES.items() if item_head in prefixes),
            None,
        )
    alias_types = _media_types_in([
        word for index, word in enumerate(alias_words, start=alias_start)
        if index not in quoted
    ])
    if len(alias_types) > 1:
        return None
    alias_type = next(iter(alias_types), None)
    if item_type is not None and alias_type is not None and item_type != alias_type:
        return None
    # Natural German often puts the type in the personal name rather than in
    # the canonical library title: ``Hitradio ... als meinen 90er Sender``.
    # The explicit type noun still keeps this parser out of generic "save X"
    # procedures, while the exact MA lookup below remains unchanged.
    media_type = item_type or alias_type
    if media_type is None:
        return None
    return MediaAliasRequest("create", alias, item, media_type, instance_hint)


def _ma_candidates(entities: Sequence[EntitySnapshot]) -> tuple[MusicAssistantInstanceCandidate, ...]:
    return tuple(
        MusicAssistantInstanceCandidate(
            entity.entity_id,
            entity.friendly_name,
            entity.area_id,
            entity.area_name,
            str(entity.config_entry_id),
        )
        for entity in entities
        if entity.domain == "media_player" and entity.integration == DOMAIN and entity.config_entry_id
    )


def _exact_hint_matches(
    hint: str, candidates: Sequence[MusicAssistantInstanceCandidate], entities: Sequence[EntitySnapshot]
) -> tuple[MusicAssistantInstanceCandidate, ...]:
    wanted = normalize_for_compare(hint)
    by_id = {entity.entity_id: entity for entity in entities}
    return tuple(
        candidate for candidate in candidates
        if wanted in {
            normalize_for_compare(candidate.player_name),
            normalize_for_compare(candidate.player_entity_id),
            *(normalize_for_compare(alias) for alias in by_id[candidate.player_entity_id].aliases),
        }
    )


def resolve_music_assistant_instance(
    request: MediaAliasRequest,
    entities: Sequence[EntitySnapshot],
    *,
    satellite_area_id: str | None,
) -> MusicAssistantInstanceResolution:
    """Resolve MA instance evidence without first-match or ID ordering."""
    candidates = _ma_candidates(entities)
    if not candidates:
        return MusicAssistantInstanceResolution(None, None)
    if request.instance_hint:
        explicit = _exact_hint_matches(request.instance_hint, candidates, entities)
        if len(explicit) == 1:
            chosen = explicit[0]
            return MusicAssistantInstanceResolution(chosen.config_entry_id, chosen.player_entity_id)
        if explicit:
            return MusicAssistantInstanceResolution(None, None, explicit)
        wanted = normalize_for_compare(request.instance_hint)
        in_room = tuple(
            candidate for candidate in candidates
            if candidate.area_name and normalize_for_compare(candidate.area_name) == wanted
        )
        if len(in_room) == 1:
            chosen = in_room[0]
            return MusicAssistantInstanceResolution(chosen.config_entry_id, chosen.player_entity_id)
        return MusicAssistantInstanceResolution(None, None, in_room or candidates)
    if satellite_area_id:
        local = tuple(candidate for candidate in candidates if candidate.area_id == satellite_area_id)
        if len(local) == 1:
            chosen = local[0]
            return MusicAssistantInstanceResolution(chosen.config_entry_id, chosen.player_entity_id)
    entries = {candidate.config_entry_id for candidate in candidates}
    if len(entries) == 1:
        return MusicAssistantInstanceResolution(next(iter(entries)), None)
    return MusicAssistantInstanceResolution(None, None, candidates)


def select_music_assistant_instance(
    text: str,
    pending: PendingMediaAliasInstanceSelection,
    entities: Sequence[EntitySnapshot],
) -> MusicAssistantInstanceResolution:
    """Select exactly one still-live offered player by name, alias or area."""
    offered = {candidate.player_entity_id: candidate for candidate in pending.candidates}
    live = [
        entity for entity in entities
        if entity.entity_id in offered
        and entity.integration == DOMAIN
        and entity.config_entry_id == offered[entity.entity_id].config_entry_id
    ]
    wanted = normalize_for_compare(text.strip().rstrip(".!?"))
    matches = [
        entity for entity in live
        if wanted in {
            normalize_for_compare(entity.friendly_name),
            normalize_for_compare(entity.area_name or ""),
            normalize_for_compare(entity.entity_id),
            *(normalize_for_compare(alias) for alias in entity.aliases),
        }
    ]
    if len(matches) != 1:
        return MusicAssistantInstanceResolution(None, None, pending.candidates)
    chosen = matches[0]
    return MusicAssistantInstanceResolution(
        str(chosen.config_entry_id), chosen.entity_id
    )


class MediaAliasStore:
    """Atomic per-HA store with globally unambiguous names and user ownership."""

    def __init__(self, hass: HomeAssistant, path: str | None = None) -> None:
        self._hass = hass
        self._lock = hass.data.setdefault(MEDIA_ALIAS_LOCK_KEY, asyncio.Lock())
        self._path = path or storage_paths_for_hass(hass).music_aliases

    async def async_list(self) -> tuple[MediaAlias, ...]:
        raw = await self._hass.async_add_executor_job(self._read, self._path)
        return tuple(self._decode(item) for item in raw)

    async def async_find_owned(
        self,
        alias: str,
        owner_user_id: str,
        *,
        media_type: str | None = None,
    ) -> MediaAlias | None:
        wanted = {normalize_for_compare(alias)}
        # The play parser deliberately removes a separate type marker from the
        # free-text source (``mein 90er Sender`` -> source ``90er``, type
        # ``radio``).  Recompose only closed type suffixes here so the locally
        # persisted alias still has to match the complete spoken name exactly.
        if media_type in _TYPE_PREFIXES:
            wanted.update(
                f"{normalize_for_compare(alias)} {marker}"
                for marker in _TYPE_PREFIXES[media_type]
            )
        matches = [
            item for item in await self.async_list()
            if item.owner_user_id == owner_user_id
            and normalize_for_compare(item.alias) in wanted
            and (media_type is None or item.media_type == media_type)
        ]
        if len(matches) > 1:
            raise ValueError("Der Medienalias ist im lokalen Speicher nicht eindeutig")
        return matches[0] if matches else None

    async def async_find_for_delete(
        self, alias: str, actor_user_id: str, *, is_admin: bool
    ) -> MediaAlias | None:
        wanted = normalize_for_compare(alias)
        matches = [
            item for item in await self.async_list()
            if normalize_for_compare(item.alias) == wanted
            and (item.owner_user_id == actor_user_id or is_admin)
        ]
        if len(matches) > 1:
            raise ValueError("Mehrere Benutzer besitzen diesen Alias; bitte verwalte ihn in der UI")
        return matches[0] if matches else None

    async def async_name_exists(self, alias: str) -> bool:
        wanted = normalize_for_compare(alias)
        return any(
            normalize_for_compare(item.alias) == wanted
            for item in await self.async_list()
        )

    async def async_save(self, alias: MediaAlias) -> None:
        async with self._lock:
            raw = await self._hass.async_add_executor_job(self._read, self._path)
            decoded = [self._decode(item) for item in raw]
            wanted = normalize_for_compare(alias.alias)
            conflicts = [item for item in decoded if normalize_for_compare(item.alias) == wanted]
            if conflicts:
                raise ValueError(f"Der Medienalias „{alias.alias}“ ist bereits vergeben")
            await self._hass.async_add_executor_job(
                self._write, self._path, [*raw, asdict(alias)]
            )

    async def async_delete(self, alias: MediaAlias, actor_user_id: str, *, is_admin: bool) -> None:
        if alias.owner_user_id != actor_user_id and not is_admin:
            raise PermissionError("Nur der Besitzer oder ein Administrator darf den Medienalias löschen")
        async with self._lock:
            raw = await self._hass.async_add_executor_job(self._read, self._path)
            decoded = [self._decode(item) for item in raw]
            matches = [index for index, current in enumerate(decoded) if current == alias]
            if len(matches) != 1:
                raise ValueError(
                    "Der Medienalias wurde inzwischen geändert oder existiert nicht mehr"
                )
            retained = [item for index, item in enumerate(raw) if index != matches[0]]
            await self._hass.async_add_executor_job(self._write, self._path, retained)

    @staticmethod
    def _read(path: str) -> list[dict[str, Any]]:
        try:
            with open(path, encoding="utf-8") as handle:
                document = json.load(handle)
        except FileNotFoundError:
            return []
        if not isinstance(document, dict) or document.get("schema_version") != MEDIA_ALIAS_SCHEMA_VERSION:
            raise ValueError("Der lokale Medienalias-Speicher ist beschädigt")
        aliases = document.get("aliases")
        if not isinstance(aliases, list) or not all(isinstance(item, dict) for item in aliases):
            raise ValueError("Der lokale Medienalias-Speicher ist beschädigt")
        return aliases

    @staticmethod
    def _write(path: str, aliases: list[dict[str, Any]]) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        write_utf8_file_atomic(
            path,
            json.dumps(
                {"schema_version": MEDIA_ALIAS_SCHEMA_VERSION, "aliases": aliases},
                ensure_ascii=False,
                indent=2,
            ),
        )

    @staticmethod
    def _decode(raw: dict[str, Any]) -> MediaAlias:
        try:
            return MediaAlias(**raw)
        except (TypeError, ValueError) as err:
            raise ValueError("Ein lokaler Medienalias ist beschädigt") from err


def media_alias_conflicts(alias: str, entities: Sequence[EntitySnapshot]) -> bool:
    """Reject collisions with device, room, person and already exposed aliases."""
    wanted = normalize_for_compare(alias)
    names: set[str] = set()
    for entity in entities:
        names.update((entity.friendly_name, *entity.aliases))
        if entity.area_name:
            names.add(entity.area_name)
        names.update(entity.area_aliases)
    return any(normalize_for_compare(name) == wanted for name in names if name)


async def async_resolve_media_alias(
    hass: HomeAssistant,
    request: MediaRequest,
    entities: Sequence[EntitySnapshot],
    *,
    owner_user_id: str | None,
    satellite_area_id: str | None,
    context: Context | None = None,
) -> MusicAssistantResolution | None:
    """Resolve one owned alias, revalidating the exact item before playback."""
    if request.op != "play" or not request.source_words or owner_user_id is None:
        return None
    spoken_alias = " ".join(request.source_words)
    alias = await MediaAliasStore(hass).async_find_owned(
        spoken_alias,
        owner_user_id,
        media_type=request.media_type,
    )
    if alias is None:
        return None
    target = resolve_media_player(
        request, entities, satellite_area_id=satellite_area_id, match_source_lists=False
    )
    if target.player is None:
        return MusicAssistantResolution(None, target.spoken, target.question)
    player = target.player
    if player.integration != DOMAIN or player.config_entry_id != alias.config_entry_id:
        return MusicAssistantResolution(
            None,
            "Dieser Medienalias gehört nicht zur Music-Assistant-Instanz des gewählten Players; "
            "ich habe nichts gestartet.",
        )
    searched = await async_search_exact_music_assistant(
        hass,
        config_entry_id=alias.config_entry_id,
        name=alias.canonical_name,
        media_type=alias.media_type,
        library_only=True,
        context=context,
    )
    valid = searched.status == "ok" and len(searched.items) == 1
    current = searched.items[0] if valid else None
    if current is None or current.uri != alias.media_id:
        return MusicAssistantResolution(
            None,
            f"Der Medienalias „{alias.alias}“ ist nicht mehr eindeutig gültig; ich habe nichts gestartet.",
        )
    typed = MusicAssistantPlan(
        operation="play",
        media_type=alias.media_type,
        query=alias.alias,
        media_id=alias.media_id,
        target_player=player.entity_id,
        queue_mode=request.enqueue,
        resolution_source="confirmed_user_media_alias",
        unique=True,
    )
    return MusicAssistantResolution(
        typed.service_call(),
        f"{player.friendly_name} spielt {alias.canonical_name}.",
        media_plan=typed,
    )


def new_media_alias(
    request: MediaAliasRequest,
    owner_user_id: str,
    config_entry_id: str,
    item: MusicAssistantItem,
) -> MediaAlias:
    """Build a validated pending record after one exact current match."""
    return MediaAlias(
        request.alias,
        owner_user_id,
        config_entry_id,
        item.media_type,
        item.name,
        item.uri,
        datetime.now(timezone.utc).isoformat(),
    )
