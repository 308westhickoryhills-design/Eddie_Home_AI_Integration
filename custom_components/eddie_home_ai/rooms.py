"""Opt-in, bounded, permission-checked controls for configured rooms."""

import asyncio
import math
import re
import time
from dataclasses import dataclass, field

from homeassistant.components.media_player.const import MediaPlayerEntityFeature
from homeassistant.const import EVENT_CALL_SERVICE, EVENT_STATE_CHANGED
from homeassistant.core import Context, callback
from homeassistant.util import dt as dt_util

from .tools import eligible

MEDIA_WORDS = re.compile(
    r"\b(play|pause|resume|stop|skip|next|previous|music|song|radio|tv|television|"
    r"mute|unmute|volume|speaker|sound|racket|tunes|channel|movie|media)\b",
    re.I,
)
PAUSE_PLAY = int(MediaPlayerEntityFeature.PAUSE | MediaPlayerEntityFeature.PLAY)
TURN_OFF = int(MediaPlayerEntityFeature.TURN_OFF)
MAX_VOICE = 120.0
IDLE_SETTLE = 0.75


def grouped(state, platform):
    attrs = state.attributes
    return bool(
        platform == "group"
        or attrs.get("device_class") == "group"
        or attrs.get("is_group")
        or attrs.get("group_members")
        or attrs.get("entity_id")
        or attrs.get("group_leader")
        or attrs.get("is_group_member")
    )


def quiet_now(profile):
    start, end = profile["quiet_start"], profile["quiet_end"]
    now = dt_util.now().strftime("%H:%M")
    if start == end:
        return False
    return start <= now < end if start < end else now >= start or now < end


def context_matches(state, context):
    return state.context.id == context.id or state.context.parent_id == context.id


def fingerprint(state):
    return tuple(
        state.attributes.get(key)
        for key in (
            "media_content_id",
            "media_content_type",
            "media_title",
            "media_artist",
            "source",
            "volume_level",
            "is_volume_muted",
        )
    )


@dataclass
class Claim:
    key: str
    entity: str
    context: Context
    original: tuple
    paused_at: object = None
    canceled: bool = False

    def observe(self, state):
        if self.canceled:
            return
        if (
            state is not None
            and state.state == "paused"
            and context_matches(state, self.context)
            and fingerprint(state) == self.original
        ):
            if self.paused_at is None:
                self.paused_at = state.last_changed
            elif state.last_changed != self.paused_at:
                self.canceled = True
        else:
            self.canceled = True


@dataclass
class VoiceSession:
    area: str
    satellite: str
    profile: dict
    started: float
    claims: dict = field(default_factory=dict)
    canceled: bool = False


@dataclass
class Vacancy:
    since: float | None = None
    acted: bool = False
    generation: int = 0

    def reset(self):
        self.since = None
        self.acted = False
        self.generation += 1


class RoomRuntime:
    def __init__(self, owner, snapshot, call):
        self.owner = owner
        self.h = owner.hass
        self.snapshot = snapshot
        self.call = call
        self.profiles = {}
        self.inventory = {}
        self.status = {}
        self.sessions = {}
        self.vacancies = {}
        self.asking = set()
        self.running = set()
        self.tasks = set()
        self.locks = {}
        self.closed = False
        self.unsub = []

    def start(self):
        self.unsub = [
            self.h.bus.async_listen(EVENT_STATE_CHANGED, self.state_changed),
            self.h.bus.async_listen(EVENT_CALL_SERVICE, self.service_called),
        ]

    def close(self):
        self.closed = True
        for remove in self.unsub:
            remove()
        for task in tuple(self.tasks):
            task.cancel()
        self.sessions.clear()
        self.vacancies.clear()
        self.asking.clear()
        self.running.clear()

    def task(self, coro):
        task = self.owner.entry.async_create_background_task(
            self.h, coro, "Eddie room manager"
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def report(self, area, message):
        self.status[area] = {"status": message}

    def cancel_music(self, text=None):
        # Unknown origin or an explicitly selected player in another room must
        # not leave a pending automatic resume. A conservative veto is harmless.
        if text is None or MEDIA_WORDS.search(text):
            for session in self.sessions.values():
                session.canceled = True
                for claim in session.claims.values():
                    claim.canceled = True

    @callback
    def service_called(self, event):
        if event.data.get("domain") not in (
            "media_player",
            "music_assistant",
            "remote",
            "androidtv",
            "adb_mdns",
        ):
            return
        if any(
            event.context.id == claim.context.id
            for session in self.sessions.values()
            for claim in session.claims.values()
        ):
            return
        self.cancel_music()

    @callback
    def state_changed(self, event):
        if self.closed:
            return
        eid = event.data.get("entity_id", "")
        old = event.data.get("old_state")
        new = event.data.get("new_state")
        for session in self.sessions.values():
            for claim in session.claims.values():
                if eid == claim.entity:
                    claim.observe(new)
        # A changed occupancy/noise input invalidates the continuous-absence
        # window immediately, including changes between inventory refreshes.
        entities = self.inventory.get("entities", {})
        sats = self.inventory.get("sats", {})
        for area, profile in self.profiles.items():
            if not profile.get("enabled"):
                continue
            v = self.vacancies.setdefault(area, Vacancy())
            keys = profile.get("presence", [])
            if any(entities.get(key, {}).get("id") == eid for key in keys):
                if new is None or new.state != "off":
                    v.reset()
            if entities.get(profile.get("noise"), {}).get("id") == eid:
                if not self.noise_quiet(new, profile):
                    v.reset()
            sat = sats.get(profile.get("satellite"), {})
            if sat.get("id") != eid:
                if any(
                    other.get("id") == eid and other.get("area_id") == area
                    for other in sats.values()
                ) and (new is None or new.state != "idle"):
                    v.reset()
                continue
            if area not in self.asking and (new is None or new.state != "idle"):
                v.reset()
            if area in self.asking:
                continue
            if new is None or new.state in ("unknown", "unavailable"):
                self.sessions.pop(area, None)
                continue
            if (
                new.state == "listening"
                and (old is None or old.state != "listening")
                and profile.get("pause") is True
                and area not in self.sessions
            ):
                session = VoiceSession(area, eid, dict(profile), time.monotonic())
                self.sessions[area] = session
                self.task(self.pause(session))
            elif (
                new.state == "idle"
                and (old is None or old.state != "idle")
                and area in self.sessions
            ):
                self.task(self.finish(self.sessions[area]))

    def apply_sync(self, reply, data, good):
        if self.closed:
            return
        old = self.profiles
        self.inventory = data
        self.profiles = reply.get("rooms", {}) if good else {}
        if not isinstance(self.profiles, dict):
            self.profiles = {}
        for area in old.keys() | self.profiles.keys():
            if old.get(area) != self.profiles.get(area):
                session = self.sessions.pop(area, None)
                if session:
                    session.canceled = True
                self.vacancies.setdefault(area, Vacancy()).reset()
                if area not in self.profiles:
                    self.status.pop(area, None)
        for area, session in tuple(self.sessions.items()):
            if time.monotonic() - session.started > MAX_VOICE:
                self.sessions.pop(area, None)
                self.report(area, "Voice timeout; resume left to you.")
        for area, profile in self.profiles.items():
            if profile.get("enabled") and area not in self.running:
                self.running.add(area)
                self.task(self.vacancy_tick(area, dict(profile)))
            elif not profile.get("enabled"):
                self.report(area, "Disabled.")

    async def fresh(self, area, profile):
        if self.closed or not self.owner.entry.options.get("local", True):
            return None
        try:
            reply = await self.call(self.h, self.owner.entry.data, "permissions")
            if (
                self.closed
                or self.profiles.get(area) != profile
                or reply.get("rooms", {}).get(area) != profile
                or profile.get("enabled") is not True
            ):
                return None
            if not self.owner.room_pipeline_ready():
                return None
            inv = self.snapshot(self.h, {})
            sat = inv["sats"].get(profile["satellite"])
            if not (
                sat
                and sat["area_id"] == area
                and sat["online"]
                and sat["ready"]
                and sat["current"] == "Eddie"
            ):
                return None
            return reply["access"], inv, sat
        except Exception:
            return None

    def target(self, fresh, area, key, domains, feature=0):
        access, inv, sat = fresh
        item = inv["entities"].get(key)
        if not (
            item
            and item.get("area_id") == area
            and item.get("available")
            and item.get("exposed")
            and item.get("control")
            and access.get(key) == "control"
            and eligible(item["id"], item["name"])
            and item["id"].split(".")[0] in domains
        ):
            return None
        state = self.h.states.get(item["id"])
        if (
            state is None
            or state.state in ("unknown", "unavailable")
            or grouped(state, item.get("platform"))
        ):
            return None
        if state.domain == "media_player":
            # Registry device association is mandatory. Avoid all voice
            # satellite devices, not just the primary room satellite.
            sat_devices = {s.get("device") for s in inv["sats"].values()}
            if (
                not item.get("device")
                or item["device"] in sat_devices
                or item["device"] == sat.get("device")
                or grouped(state, item.get("platform"))
                or int(state.attributes.get("supported_features", 0)) & feature
                != feature
            ):
                return None
        return state

    def active_session(self, session):
        return (
            not self.closed
            and not session.canceled
            and self.sessions.get(session.area) is session
            and time.monotonic() - session.started <= MAX_VOICE
        )

    def all_idle(self, fresh, area):
        return all(
            (state := self.h.states.get(s["id"])) is not None and state.state == "idle"
            for s in fresh[1]["sats"].values()
            if s.get("area_id") == area
        )

    async def pause(self, session):
        area = session.area
        async with self.locks.setdefault(area, asyncio.Lock()):
            if not self.active_session(session):
                return
            fresh = await self.fresh(area, session.profile)
            if fresh is None or not self.active_session(session):
                if self.sessions.get(area) is session:
                    self.sessions.pop(area, None)
                return
            # Multiple selected proxies for one physical device are ambiguous.
            devices = [
                fresh[1]["entities"].get(key, {}).get("device")
                for key in session.profile["pause_players"]
            ]
            for key in session.profile["pause_players"]:
                if not self.active_session(session):
                    break
                sat_state = self.h.states.get(session.satellite)
                if sat_state is None or sat_state.state != "listening":
                    break
                # Revalidate between successive commands.
                fresh = await self.fresh(area, session.profile)
                if fresh is None or not self.active_session(session):
                    break
                sat_state = self.h.states.get(session.satellite)
                item = fresh[1]["entities"].get(key, {})
                if (
                    sat_state is None
                    or sat_state.state != "listening"
                    or devices.count(item.get("device")) != 1
                    or any(
                        (other := self.h.states.get(s["id"])) is None
                        or other.state != "idle"
                        for s in fresh[1]["sats"].values()
                        if s.get("area_id") == area and s["id"] != session.satellite
                    )
                ):
                    continue
                state = self.target(fresh, area, key, {"media_player"}, PAUSE_PLAY)
                if (
                    state is None
                    or state.state != "playing"
                    or not self.h.services.has_service("media_player", "media_pause")
                ):
                    continue
                claim = Claim(key, state.entity_id, Context(), fingerprint(state))
                session.claims[key] = claim
                try:
                    async with asyncio.timeout(4):
                        await self.h.services.async_call(
                            "media_player",
                            "media_pause",
                            {"entity_id": claim.entity},
                            blocking=True,
                            context=claim.context,
                        )
                    current = self.h.states.get(claim.entity)
                    if current is not None and current.state == "paused":
                        claim.observe(current)
                except Exception:
                    claim.canceled = True
            if session.claims:
                self.report(area, "Voice priority active.")

    async def finish(self, session):
        area = session.area
        # Avoid a short idle transition between two wake-word turns.
        await asyncio.sleep(IDLE_SETTLE)
        async with self.locks.setdefault(area, asyncio.Lock()):
            if self.sessions.get(area) is not session:
                return
            sat = self.h.states.get(session.satellite)
            if sat is None or sat.state != "idle":
                return
            try:
                for claim in session.claims.values():
                    if (
                        not self.active_session(session)
                        or claim.canceled
                        or claim.paused_at is None
                    ):
                        continue
                    fresh = await self.fresh(area, session.profile)
                    if fresh is None or not self.active_session(session):
                        break
                    state = self.target(
                        fresh, area, claim.key, {"media_player"}, PAUSE_PLAY
                    )
                    if (
                        not self.all_idle(fresh, area)
                        or state is None
                        or state.entity_id != claim.entity
                        or state.state != "paused"
                        or state.last_changed != claim.paused_at
                        or not context_matches(state, claim.context)
                        or fingerprint(state) != claim.original
                        or claim.canceled
                        or not self.h.services.has_service("media_player", "media_play")
                    ):
                        continue
                    try:
                        async with asyncio.timeout(4):
                            await self.h.services.async_call(
                                "media_player",
                                "media_play",
                                {"entity_id": claim.entity},
                                blocking=True,
                                context=claim.context,
                            )
                    except Exception:
                        pass
            finally:
                if self.sessions.get(area) is session:
                    self.sessions.pop(area, None)
                self.report(area, "Voice turn finished.")

    def noise_quiet(self, state, profile):
        if state is None:
            return False
        try:
            value = float(state.state)
            age = (dt_util.utcnow() - state.last_reported).total_seconds()
            return (
                state.attributes.get("unit_of_measurement", "").lower() == "dbfs"
                and math.isfinite(value)
                and -120 <= value <= 0
                and 0 <= age < 45
                and value <= profile["noise_threshold"]
            )
        except (ValueError, TypeError, AttributeError):
            return False

    def vacancy_reason(self, area, profile, fresh):
        if quiet_now(profile):
            return "Quiet hours; no prompts or shutdown."
        if profile["snooze_until"] > time.time():
            return "Snoozed."
        if not self.all_idle(fresh, area):
            return "Voice satellite busy or unavailable."
        access, inv, _ = fresh
        if not profile["presence"]:
            return "Choose at least one presence or bed sensor."
        continuous = False
        for key in profile["presence"]:
            item = inv["entities"].get(key, {})
            state = self.h.states.get(item["id"]) if item else None
            if not (
                item.get("area_id") == area
                and item.get("exposed")
                and access.get(key) == "read"
                and state is not None
                and state.domain == "binary_sensor"
                and state.state in ("on", "off")
            ):
                return "Presence sensor unavailable or not approved."
            continuous = continuous or item.get("kind") in ("occupancy", "presence")
            if state.state == "on":
                return "Occupied or bed occupied."
        if profile["mode"] == "auto" and not continuous:
            return "Auto-off needs a continuous occupancy/presence sensor."
        if profile["noise"]:
            key = profile["noise"]
            item = inv["entities"].get(key, {})
            state = self.h.states.get(item["id"]) if item else None
            if (
                item.get("area_id") != area
                or not item.get("exposed")
                or access.get(key) != "read"
                or state is None
                or state.domain != "sensor"
                or not self.noise_quiet(state, profile)
            ):
                return "Ambient noise active, stale, or unavailable."
        return None

    def shutdown_targets(self, area, profile, fresh):
        devices = [
            fresh[1]["entities"].get(key, {}).get("device")
            for key in profile["shutdown"]
            if fresh[1]["entities"]
            .get(key, {})
            .get("id", "")
            .startswith("media_player.")
        ]
        for key in profile["shutdown"]:
            state = self.target(fresh, area, key, {"light", "media_player"}, TURN_OFF)
            if state is None:
                continue
            if (
                state.domain == "media_player"
                and devices.count(fresh[1]["entities"][key].get("device")) != 1
            ):
                continue
            if state.state in ("on", "playing", "paused", "idle", "buffering"):
                yield key, state

    async def vacancy_tick(self, area, profile):
        try:
            v = self.vacancies.setdefault(area, Vacancy())
            fresh = await self.fresh(area, profile)
            if fresh is None:
                v.reset()
                self.report(area, "Room permissions or satellite not ready.")
                return
            if area in self.sessions or area in self.asking:
                return
            reason = self.vacancy_reason(area, profile, fresh)
            if reason:
                v.reset()
                self.report(area, reason)
                return
            if v.since is None:
                v.since = time.monotonic()
            if time.monotonic() - v.since < profile["quiet_minutes"] * 60:
                self.report(area, "Watching for continuous vacancy.")
                return
            targets = list(self.shutdown_targets(area, profile, fresh))
            if not targets:
                self.report(area, "Vacant; no eligible selected devices are on.")
                return
            if profile["mode"] == "monitor":
                self.report(
                    area, "Vacant; would turn off selected devices (monitor only)."
                )
                return
            if v.acted:
                self.report(area, "Vacancy handled; waiting for new activity.")
                return
            v.acted = True
            generation = v.generation
            if profile["mode"] == "ask":
                try:
                    from homeassistant.components.assist_satellite.const import (
                        AssistSatelliteEntityFeature,
                    )

                    ask_feature = int(AssistSatelliteEntityFeature.START_CONVERSATION)
                except (ImportError, AttributeError):
                    ask_feature = 0
                if (
                    not ask_feature
                    or not int(fresh[2].get("features", 0)) & ask_feature
                    or not self.h.services.has_service(
                        "assist_satellite", "ask_question"
                    )
                ):
                    self.report(area, "Satellite does not support room check-ins.")
                    return
                self.asking.add(area)
                self.report(area, "Asking whether to turn off selected devices.")
                try:
                    async with asyncio.timeout(40):
                        answer = await self.h.services.async_call(
                            "assist_satellite",
                            "ask_question",
                            {
                                "entity_id": fresh[2]["id"],
                                "question": "It's awfully quiet. Should I turn off the selected lights and media?",
                                "answers": [
                                    {
                                        "id": "yes",
                                        "sentences": [
                                            "yes",
                                            "yes please",
                                            "turn them off",
                                        ],
                                    },
                                    {
                                        "id": "no",
                                        "sentences": [
                                            "no",
                                            "not yet",
                                            "leave them on",
                                            "later",
                                        ],
                                    },
                                ],
                            },
                            blocking=True,
                            return_response=True,
                        )
                except Exception:
                    answer = None
                finally:
                    self.asking.discard(area)
                if not isinstance(answer, dict) or answer.get("id") != "yes":
                    self.report(area, "No affirmative answer; left devices unchanged.")
                    return
                # The service normally sets idle before returning; tolerate a bounded
                # delayed state update without acting during a subsequent voice turn.
                for _ in range(8):
                    if self.closed or v.generation != generation:
                        return
                    if self.all_idle(fresh, area):
                        break
                    await asyncio.sleep(0.25)
            elif profile["mode"] != "auto":
                return
            sent = 0
            for key, _ in targets:
                current = await self.fresh(area, profile)
                if (
                    current is None
                    or v.generation != generation
                    or self.vacancy_reason(area, profile, current)
                    or area in self.sessions
                ):
                    break
                state = dict(self.shutdown_targets(area, profile, current)).get(key)
                if state is None or not self.h.services.has_service(
                    state.domain, "turn_off"
                ):
                    continue
                try:
                    async with asyncio.timeout(4):
                        await self.h.services.async_call(
                            state.domain,
                            "turn_off",
                            {"entity_id": state.entity_id},
                            blocking=True,
                            context=Context(),
                        )
                    sent += 1
                except Exception:
                    pass
            self.report(
                area,
                "Sent approved shutdown requests."
                if sent
                else "No shutdown: conditions changed.",
            )
        except Exception:
            self.report(area, "Room check unavailable; no further action.")
        finally:
            self.running.discard(area)
