"""Exact household phrase shortcuts; declarations only, no arbitrary services."""

import re

ACTIONS = {
    "resume_music": ("media", "resume music", "Resume music in this room"),
    "pause_music": ("media", "pause music", "Pause music in this room"),
    "stop_music": ("media", "stop music", "Stop music in this room"),
    "tv_on": ("tv", "tv_on", "Turn on this room's TV"),
    "tv_off": ("tv", "tv_off", "Turn off this room's TV"),
    "tv_up": ("tv", "tv_up", "TV volume up one step"),
    "tv_down": ("tv", "tv_down", "TV volume down one step"),
    "tv_mute": ("tv", "tv_mute", "Mute this room's TV"),
    "tv_unmute": ("tv", "tv_unmute", "Unmute this room's TV"),
    "tv_pause": ("tv", "tv_pause", "Pause this room's TV"),
    "tv_resume": ("tv", "tv_resume", "Resume this room's TV"),
    "solar": ("metric", "Solar", "Solar production"),
    "demand": ("metric", "Home demand", "House power use"),
    "grid": ("metric", "Grid", "Grid power"),
    "battery": ("metric", "Battery charge", "Battery charge"),
    "battery_power": ("metric", "Battery power", "Battery power"),
    "runtime": ("metric", "Battery runtime", "Estimated battery runtime"),
    "hvac": ("metric", "HVAC", "Thermostat status"),
    "temperature": ("metric", "Temperature", "Temperature"),
    "humidity": ("metric", "Humidity", "Humidity"),
    "freezer": ("metric", "Freezer", "Freezer temperature"),
}

_GROUPS = {
    "resume_music": (
        "keep the music going",
        "keep playing music",
        "music please",
        "music on",
        "let the music play",
        "carry on playing music",
        "continue playing music",
        "start the music again",
        "back to the music",
        "bring back the music",
        "continue the music",
    ),
    "pause_music": (
        "music pause",
        "hold the music",
        "hold the tunes",
        "take a music break",
        "give the music a break",
        "pause the tunes",
        "pause playback here",
        "can you pause the music",
        "could you pause the music",
        "pause our music",
    ),
    "stop_music": (
        "music off",
        "cut the music",
        "cut the tunes",
        "kill the tunes",
        "kill the music",
        "kill music",
        "stop playing music",
        "stop playing the music",
        "turn off music",
        "turn off the music",
        "that's enough music",
        "no more music",
        "shut the music off",
        "shut off the music",
        "stop the tunes",
        "stop playing the tunes",
        "can you stop the music",
        "end the music",
    ),
    "tv_on": (
        "tv on",
        "television on",
        "turn on the tv",
        "turn on tv",
        "turn the tv on",
        "turn on the television",
        "switch on the tv",
        "switch the tv on",
        "start the tv",
        "fire up the tv",
    ),
    "tv_off": (
        "tv off",
        "television off",
        "turn off the tv",
        "turn off tv",
        "turn the tv off",
        "turn off the television",
        "switch off the tv",
        "switch the tv off",
        "shut off the tv",
        "shut the tv off",
        "kill the tv",
    ),
    "tv_up": (
        "tv volume up",
        "turn up the tv",
        "turn the tv up",
        "louder tv",
        "make the tv louder",
        "raise the tv volume",
        "increase tv volume",
        "volume up on the tv",
        "tv louder",
    ),
    "tv_down": (
        "tv volume down",
        "turn down the tv",
        "turn the tv down",
        "quieter tv",
        "make the tv quieter",
        "lower the tv volume",
        "decrease tv volume",
        "volume down on the tv",
        "tv quieter",
    ),
    "tv_mute": (
        "mute the tv",
        "mute tv",
        "tv mute",
        "silence the tv",
        "mute the television",
        "quiet the tv",
        "mute tv audio",
    ),
    "tv_unmute": (
        "unmute the tv",
        "unmute tv",
        "tv unmute",
        "restore tv audio",
        "turn the tv sound back on",
        "unmute the television",
    ),
    "tv_pause": (
        "pause tv",
        "pause the tv",
        "tv pause",
        "pause the television",
        "hold the tv",
        "pause the show",
    ),
    "tv_resume": (
        "resume tv",
        "resume the tv",
        "tv resume",
        "resume the television",
        "continue the show",
        "keep the tv playing",
    ),
    "solar": (
        "solar check",
        "solar report",
        "sun power",
        "how much solar do we have",
        "how's the solar doing",
        "how much sun power are we making",
    ),
    "demand": (
        "power usage",
        "house power check",
        "house load",
        "how much electricity are we using",
        "how much juice are we using",
    ),
    "grid": (
        "grid check",
        "grid status",
        "grid power check",
        "how much power from the grid",
    ),
    "battery": (
        "battery check",
        "battery status",
        "battery percentage",
        "how are the batteries doing",
        "how much battery is left",
        "battery level",
    ),
    "battery_power": (
        "battery power check",
        "battery discharge rate",
        "how much power are the batteries using",
    ),
    "runtime": (
        "battery runtime",
        "battery time left",
        "how much battery time do we have",
        "how long have we got on battery",
    ),
    "hvac": ("thermostat check", "thermostat status", "hvac check", "heating status"),
    "temperature": (
        "temperature check",
        "temperature report",
        "how warm is it",
        "how cold is it",
    ),
    "humidity": ("humidity check", "humidity report", "how humid is it"),
    "freezer": (
        "freezer check",
        "freezer status",
        "freezer temperature",
        "how cold is the freezer",
    ),
}
DEFAULT_PHRASES = {
    phrase: action for action, phrases in _GROUPS.items() for phrase in phrases
}
# Bare control words and ordinary command prefixes cannot be repurposed by
# user-defined phrases. The exact TV and transport variants above are deliberate.
_RESERVED = re.compile(
    r"^(?:play|pause|resume|stop|turn|switch|activate|read|check|open|close|lock|unlock|arm|disarm|set|delete|goodbye|never mind|end conversation|alexa|eddie|cancel|what is|what's)(?: |$)"
)


def normalize(text):
    if not isinstance(text, str) or len(text) > 100 or not text.isprintable():
        return ""
    text = text.strip().lower().replace("\u2019", "'").rstrip("?.!")
    text = re.sub(r"^(?:please|so|accept|alexa)[, ]+", "", text, count=1)
    text = " ".join(text.split())
    if not re.fullmatch(r"[a-z0-9][a-z0-9 '\-]{1,79}", text):
        return ""
    return text


def valid_custom(phrase, action):
    return (
        action in ACTIONS
        and bool(phrase)
        and len(phrase.split()) >= 2
        and phrase not in DEFAULT_PHRASES
        and not _RESERVED.match(phrase)
    )


def resolve(text, phrases):
    key = normalize(text)
    if not key or not isinstance(phrases, dict):
        return None
    action = phrases.get(key)
    if not isinstance(action, str) or action not in ACTIONS:
        return None
    if key in DEFAULT_PHRASES:
        if action != DEFAULT_PHRASES[key]:
            return None
    elif not valid_custom(key, action):
        return None
    kind, value, _ = ACTIONS[action]
    return kind, value
