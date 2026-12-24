import math
import re
from datetime import UTC, datetime

ACTIONS = {
    "light": {"turn_on", "turn_off"},
    "fan": {"turn_on", "turn_off"},
    "media_player": {"media_play", "media_pause", "media_stop"},
    "scene": {"turn_on"},
}
DOMAINS = set(ACTIONS) | {"sensor", "binary_sensor", "climate", "weather", "calendar"}
BLOCK = re.compile(
    r"pump|garage|gate|inverter|alarm|lock|heater|furnace|boiler|motor|valve|door|relay|charger|outlet|breaker|siren",
    re.IGNORECASE,
)


def eligible(entity, name):
    return bool(
        re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity)
        and entity.split(".")[0] in ACTIONS
        and not BLOCK.search(entity + " " + name)
    )


def validate(item, permission, action, args):
    entity = item["id"]
    domain = entity.split(".")[0]
    if (
        not item["exposed"]
        or permission not in ("read", "control")
        or domain not in DOMAINS
        or not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity)
        or args != {}
    ):
        raise ValueError()
    if action != "read" and (
        permission != "control"
        or not item["control"]
        or not eligible(entity, item["name"])
        or action not in ACTIONS.get(domain, set())
        or (action == "media_stop" and item.get("platform") != "music_assistant")
    ):
        raise ValueError()
    return entity


def spoken_confirmation(action, name, target_area, origin_area):
    """Short deterministic acknowledgments, not claims of verified playback."""
    here = bool(origin_area and target_area == origin_area)
    if action == "music_request":
        return "You got it. Starting the music" if here else f"Starting music on {name}"
    if action == "media_pause":
        return "All right, pausing" if here else f"Pausing {name}"
    if action == "media_play":
        return "Picking up where we left off" if here else f"Resuming {name}"
    if action == "media_stop":
        return "All right, stopping the music" if here else f"Stopping music on {name}"
    if action == "turn_on":
        return f"Turning on {name}"
    if action == "turn_off":
        return f"Turning off {name}"
    raise ValueError()


# All TV operations are typed and limited to common Home Assistant media-player actions.
TV_ACTIONS = {
    "tv_on": ("turn_on", {}, "TURN_ON", "Turning on the TV"),
    "tv_off": ("turn_off", {}, "TURN_OFF", "Turning off the TV"),
    "tv_up": ("volume_up", {}, "VOLUME_STEP", "Turning the TV up"),
    "tv_down": ("volume_down", {}, "VOLUME_STEP", "Turning the TV down"),
    "tv_mute": (
        "volume_mute",
        {"is_volume_muted": True},
        "VOLUME_MUTE",
        "Muting the TV",
    ),
    "tv_unmute": (
        "volume_mute",
        {"is_volume_muted": False},
        "VOLUME_MUTE",
        "Unmuting the TV",
    ),
    "tv_pause": ("media_pause", {}, "PAUSE", "Pausing the TV"),
    "tv_resume": ("media_play", {}, "PLAY", "Resuming the TV"),
}
_TV_PLATFORMS = {
    "androidtv",
    "androidtv_remote",
    "adb_mdns",
    "fire_tv",
    "webostv",
    "samsungtv",
    "braviatv",
    "roku",
}


def tv_target(items, access, area_id, action):
    if not area_id or action not in TV_ACTIONS:
        raise ValueError()
    found = [
        key
        for key, item in items.items()
        if item.get("area_id") == area_id
        and item.get("available")
        and item.get("exposed")
        and item.get("control")
        and access.get(key) == "control"
        and item["id"].startswith("media_player.")
        and item.get("platform") != "music_assistant"
        and (
            item.get("kind") == "tv"
            or (
                item.get("platform") in _TV_PLATFORMS
                and item.get("kind") not in ("speaker", "receiver", "projector")
            )
        )
        and eligible(item["id"], item["name"])
    ]
    if len(found) != 1:
        raise ValueError()
    key = found[0]
    item = items[key]
    validate(item, access.get(key), "read", {})
    return key, TV_ACTIONS[action]


def command_text(text):
    # Common harmless wake-word transcription prefixes; never fuzzy-match devices.
    text = text.strip().rstrip("?.!").replace("Ã¢â‚¬â„¢", "'")
    return re.sub(
        r"^(?:please|so|accept|alexa)[, ]+", "", text, count=1, flags=re.I
    ).strip()


def names(item):
    return {
        str(n).strip().replace("Ã¢â‚¬â„¢", "'").lower()
        for n in [
            item["name"],
            item["id"],
            item.get("area", "") + " " + item["name"],
            *item.get("aliases", []),
        ]
        if n
    }


def unique_in_room(found, items, area_id):
    if len(found) > 1 and area_id:
        here = [k for k in found if items[k].get("area_id") == area_id]
        if len(here) == 1:
            return here
    return found


_ROOM_MEDIA_NAMES = {"music", "music here", "speaker", "speaker here", "playback"}


def approved_room_players(items, access, area_id):
    if not area_id:
        return []
    return [
        k
        for k, item in items.items()
        if item.get("area_id") == area_id
        and item.get("platform") == "music_assistant"
        and item.get("available")
        and item.get("exposed")
        and item.get("control")
        and access.get(k) == "control"
        and item["id"].startswith("media_player.")
        and eligible(item["id"], item["name"])
    ]


def bare_stop(items, access, area_id, state_of):
    """Only stop active approved music; otherwise retain conversation-end behavior."""
    candidates = approved_room_players(items, access, area_id)
    if len(candidates) != 1:
        return []
    key = candidates[0]
    if state_of(items[key]["id"]) not in ("playing", "paused", "buffering"):
        return []
    validate(items[key], access.get(key), "media_stop", {})
    return [(key, "media_stop")]


def parse(text, items, access, area_id=None):
    clean = command_text(text).lower()
    # Exact short transport commands must not reach a language model that
    # could claim to control an entity without actually doing so.
    if clean in ("pause", "resume", "play"):
        clean += " music"
    if clean in (
        "kill music",
        "kill the music",
        "stop playing music",
        "stop playing the music",
        "turn off music",
        "turn off the music",
    ):
        clean = "stop music"
    clean = (
        re.sub(r"^turn (.+) (on|off)$", r"turn \2 \1", clean)
        if not clean.startswith(("turn on ", "turn off "))
        else clean
    )
    match = re.fullmatch(
        r"(turn on|turn off|play|pause|resume|stop|activate|read|check|what is|what's) (.+)",
        clean,
    )
    if not match:
        return []
    verb, targets = match.groups()
    if verb == "stop" and targets.removeprefix("the ") not in _ROOM_MEDIA_NAMES:
        target_name = targets.removeprefix("the ")
        if not any(
            target_name in names(item)
            and item.get("platform") == "music_assistant"
            and item["id"].startswith("media_player.")
            for item in items.values()
        ):
            return []
    action = {
        "turn on": "turn_on",
        "turn off": "turn_off",
        "activate": "turn_on",
        "play": "media_play",
        "resume": "media_play",
        "pause": "media_pause",
        "stop": "media_stop",
    }.get(verb, "read")
    result = []
    for name in targets.split(" and "):
        name = name.strip().removeprefix("the ")
        if (
            action in ("media_play", "media_pause", "media_stop")
            and name in _ROOM_MEDIA_NAMES
        ):
            # Generic transport commands always mean this registered room.
            # Never follow an alias like "music" to another room.
            if not area_id:
                raise ValueError()
            found = approved_room_players(items, access, area_id)
        else:
            found = unique_in_room(
                [k for k, i in items.items() if name in names(i)], items, area_id
            )
        if (
            not found
            and action == "read"
            and verb.startswith("what")
            and not result
            and " and " not in targets
        ):
            return []
        if len(found) != 1 or not name or name in ("all", "*"):
            raise ValueError()
        k = found[0]
        validate(items[k], access.get(k), action, {})
        if (k, action) not in result:
            result.append((k, action))
    if len(result) > 8:
        raise ValueError()
    return result


_MUSIC_TYPES = {
    "artist": "artist",
    "band": "artist",
    "group": "artist",
    "album": "album",
    "record": "album",
    "track": "track",
    "song": "track",
    "playlist": "playlist",
}
_BLOCK_MEDIA_TEXT = re.compile(
    r"[\x00-\x1f]|[a-z][a-z0-9+.-]*://|www[.]|(?:https?|file):", re.I
)
_RESERVED = {
    "music",
    "something",
    "anything",
    "next",
    "next track",
    "next song",
    "previous",
    "previous track",
    "previous song",
    "pause",
    "resume",
    "stop",
    "all",
}


def validate_music(item, permission, args):
    # Independent, strictly typed path for the existing Music Assistant integration.
    if (
        permission != "control"
        or not item.get("exposed")
        or not item.get("control")
        or not item.get("available")
        or item.get("platform") != "music_assistant"
        or not item["id"].startswith("media_player.")
        or not eligible(item["id"], item["name"])
        or not isinstance(args, dict)
        or set(args) - {"media_id", "media_type", "artist"}
        or "media_id" not in args
        or (
            "media_type" in args
            and (
                not isinstance(args["media_type"], str)
                or args["media_type"] not in set(_MUSIC_TYPES.values())
            )
        )
        or ("artist" in args and args.get("media_type") != "track")
    ):
        raise ValueError()
    for field in ("media_id", "artist"):
        if field in args:
            value = args[field]
            if (
                not isinstance(value, str)
                or not 1 <= len(value) <= 200
                or not value.strip()
                or _BLOCK_MEDIA_TEXT.search(value)
                or re.match(r"^(?:[a-z][a-z0-9+.-]*:|[/\\\\])", value.strip(), re.I)
                or value.lower().strip() in _RESERVED
                or re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", value)
            ):
                raise ValueError()
    return item["id"]


def route_music(text, items, access, area_id=None):
    """Return a registry key and validated Music Assistant data, or None for other intents.

    Never guess a room, use fuzzy matching, or fall back to a globally selected player.
    Known device-only play requests retain the original media_play route.
    """
    match = re.fullmatch(r"play (.+)", command_text(text), flags=re.I)
    if not match:
        return None
    query = match[1].strip()
    lower = query.lower()
    if lower.removeprefix("the ") in _ROOM_MEDIA_NAMES or any(
        lower in names(item) for item in items.values()
    ):
        return None
    if re.search(
        r"\b(?:and|then)\s+(?:turn|switch|open|close|pause|stop|activate|set)\b", lower
    ):
        raise ValueError()
    # Only exact names/aliases/areas at the end of the utterance count as an address.
    # Build from all media players, not just allowed players, so a denied target cannot
    # silently fall back to a different speaker.
    media = {k: i for k, i in items.items() if i["id"].startswith("media_player.")}
    addresses = {}
    for key, item in media.items():
        for label in names(item) | (
            {item["area"].lower().replace("Ã¢â‚¬â„¢", "'")}
            if item.get("area")
            else set()
        ):
            if label:
                addresses.setdefault(label, set()).add(key)
    explicit = None
    for label in sorted(addresses, key=len, reverse=True):
        for prep in (" in the ", " on the ", " using the ", " in ", " on ", " using "):
            suffix = prep + label
            if lower.endswith(suffix):
                candidate = (
                    len(suffix),
                    addresses[label],
                    query[: -len(suffix)].strip(),
                )
                if explicit is None or candidate[0] > explicit[0]:
                    explicit = candidate
    if explicit:
        _, keys, query = explicit
        candidates = [k for k in keys if media[k].get("platform") == "music_assistant"]
        if len(candidates) != 1:
            raise ValueError()
    else:
        # A phrase that sounds like a different speaker address must not play in this room.
        if re.search(
            r" (?:on|in|using) (?:the )?.*\b(?:speaker|echo|room|tv|player)$", lower
        ):
            raise ValueError()
        if not area_id:
            raise ValueError()
        candidates = [
            k
            for k, item in media.items()
            if item.get("area_id") == area_id
            and item.get("platform") == "music_assistant"
            and item.get("available")
            and item.get("exposed")
            and item.get("control")
            and access.get(k) == "control"
        ]
        if len(candidates) != 1:
            raise ValueError()
    # Parse only a small explicit media grammar; otherwise let Music Assistant
    # choose from the user's existing configured library.
    args = {}
    typed = re.fullmatch(
        r"(?:the )?(artist|band|group|album|record|song|track|playlist) (.+)",
        query,
        re.I,
    )
    by = re.fullmatch(r"music by (.+)", query, re.I)
    if typed:
        args["media_type"] = _MUSIC_TYPES[typed[1].lower()]
        query = typed[2].strip()
    elif by:
        args["media_type"] = "artist"
        query = by[1].strip()
    if args.get("media_type") in (None, "track"):
        by_track = re.fullmatch(r"(.+) by (.+)", query, re.I)
        if by_track:
            args["media_type"] = "track"
            query, args["artist"] = by_track[1].strip(), by_track[2].strip()
    args["media_id"] = query
    key = candidates[0]
    validate_music(items[key], access.get(key), args)
    return key, args


def originating_area(sats, device_id, satellite_id):
    """Resolve a registered online satellite, never arbitrary context or a default."""
    if satellite_id:
        match = [
            s for s in sats.values() if s["id"] == satellite_id and s.get("online")
        ]
        if len(match) != 1:
            return None
        if device_id and match[0].get("device") != device_id:
            # Conflicting identifiers must not authorize room inference.
            return None
        return match[0].get("area_id") or None
    if not device_id:
        return None
    match = [
        s for s in sats.values() if s.get("device") == device_id and s.get("online")
    ]
    areas = {s.get("area_id") for s in match}
    return (
        next(iter(areas))
        if len(areas) == 1 and None not in areas and "" not in areas
        else None
    )


_METRIC_PHRASES = (
    (
        "Solar",
        r"how much solar (?:power )?(?:are we producing|is being produced)|what(?: is|'s) (?:our|the) (?:current )?solar (?:output|production|power)",
    ),
    (
        "Home demand",
        r"how much power (?:is the house using|are we using)|what(?: is|'s) (?:our|the) (?:current )?(?:home demand|house power consumption)",
    ),
    (
        "Grid",
        r"how much power (?:are we importing from|are we exporting to) the grid|what(?: is|'s) (?:our|the) (?:current )?grid power",
    ),
    (
        "Battery charge",
        r"how (?:charged|full) (?:is the battery|are the batteries)|what(?: is|'s) (?:our|the) (?:current )?battery (?:charge|percentage|state of charge)",
    ),
    (
        "Battery runtime",
        r"how long (?:will|can) (?:the battery|the batteries) last|what(?: is|'s) (?:our|the) (?:current )?battery runtime",
    ),
    ("Battery power", r"what(?: is|'s) (?:our|the) (?:current )?battery power"),
    (
        "HVAC",
        r"what(?: is|'s) (?:our|the) (?:current )?(?:hvac|thermostat) (?:mode|status)",
    ),
    ("Freezer", r"what(?: is|'s) the (?:current )?freezer temperature"),
)


def local_metric(text):
    """Strict household-status questions only, never settings or broad keywords."""
    command = command_text(text).lower()
    for name, pattern in _METRIC_PHRASES:
        if re.fullmatch(pattern, command):
            return name
    return None


def reading(state):
    if state.state in ("unavailable", "unknown"):
        return "unavailable"
    age = (datetime.now(UTC) - state.last_updated).total_seconds()
    if age > 3600 or age < -60:
        return "stale"
    unit = state.attributes.get("unit_of_measurement", "")
    if unit and not math.isfinite(float(state.state)):
        return "unavailable"
    return f"{state.state} {unit}".strip()


def runtime(capacity, soc, power):
    if not (0 < capacity <= 10000 and 0 <= soc <= 100 and power > 0):
        raise ValueError()
    return f"About {capacity * soc * 10 / power:.1f} hours assuming constant discharge, all remaining capacity usable and no losses."


UNITS = {
    "Solar": {"W", "kW"},
    "Home demand": {"W", "kW"},
    "Grid": {"W", "kW"},
    "Battery power": {"W", "kW"},
    "Battery charge": {"%"},
    "Humidity": {"%"},
    "Freezer": {"Ã‚Â°C", "Ã‚Â°F"},
    "Temperature": {"Ã‚Â°C", "Ã‚Â°F"},
}


def monitor(label, lookup, capacity):
    try:
        if label == "Battery runtime":
            soc = lookup("Battery charge")
            power = lookup("Battery power")
            for name, state in (("Battery charge", soc), ("Battery power", power)):
                if (
                    reading(state) in ("stale", "unavailable")
                    or state.attributes.get("unit_of_measurement") not in UNITS[name]
                ):
                    raise ValueError()
            return runtime(
                capacity,
                float(soc.state),
                float(power.state)
                * (1000 if power.attributes["unit_of_measurement"] == "kW" else 1),
            )
        state = lookup(label)
        value = reading(state)
        if value in ("stale", "unavailable"):
            return label + " is " + value
        if label == "HVAC":
            if state.domain != "climate":
                raise ValueError()
            return (
                "HVAC mode "
                + value
                + ", action "
                + str(state.attributes.get("hvac_action", "unknown"))
            )
        unit = state.attributes.get("unit_of_measurement")
        if unit not in UNITS[label]:
            raise ValueError()
        if unit == "%" and not 0 <= float(state.state) <= 100:
            return label + " is outside its expected range"
        return label + ": " + value
    except (KeyError, AttributeError, ValueError, TypeError):
        return label + " unavailable. Check sensor, units, freshness and permissions."
