import asyncio
import hashlib
from datetime import timedelta

from homeassistant.components import conversation
from homeassistant.components.assist_pipeline import pipeline
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.components.media_player.const import MediaPlayerEntityFeature
from homeassistant.helpers import (
    area_registry,
    device_registry,
    entity_registry,
    intent,
)
from homeassistant.helpers.event import async_track_time_interval

from . import call
from .phrases import resolve
from .rooms import RoomRuntime, grouped
from .tools import (
    DOMAINS,
    bare_stop,
    command_text,
    eligible,
    local_metric,
    monitor,
    originating_area,
    parse,
    reading,
    route_music,
    spoken_confirmation,
    tv_target,
    validate,
    validate_music,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Eddie(entry)])


def snapshot(hass, access):
    registry = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)
    areas = area_registry.async_get(hass)
    data = {
        "entities": {},
        "sats": {},
        "stt": [],
        "tts": [],
        "phrase_support": True,
        "room_support": True,
    }
    selectors = {}
    for state in hass.states.async_all():
        domain = state.domain
        if domain in ("stt", "tts"):
            data[domain].append(state.entity_id)
            continue
        if domain not in DOMAINS | {"select", "assist_satellite"}:
            continue
        e = registry.async_get(state.entity_id)
        if not e:
            continue
        if domain == "select":
            if (
                e.device_id
                and e.unique_id.endswith("-pipeline")
                and e.translation_key == "pipeline"
            ):
                selectors.setdefault(e.device_id, []).append(state)
            continue
        device = devices.async_get(e.device_id) if e.device_id else None
        area_id = e.area_id or (device.area_id if device else None)
        area = areas.async_get_area(area_id) if area_id else None
        item = dict(
            id=state.entity_id,
            name=state.name,
            area=area.name if area else "",
            area_id=area_id if area else None,
            available=state.state not in ("unavailable", "unknown"),
            platform=e.platform,
        )
        if domain == "assist_satellite":
            data["sats"][e.id] = dict(
                **item,
                device=e.device_id,
                online=state.state not in ("unavailable", "unknown"),
                features=state.attributes.get("supported_features", 0),
            )
            continue
        exposed = async_should_expose(hass, "conversation", state.entity_id)
        item.update(
            exposed=exposed,
            control=eligible(state.entity_id, state.name),
            aliases=[a for a in e.aliases if isinstance(a, str)],
            unit=state.attributes.get("unit_of_measurement", ""),
            kind=state.attributes.get("device_class", ""),
            model=device.model if device else "",
            device=e.device_id,
            features=state.attributes.get("supported_features", 0),
            group=grouped(state, e.platform),
        )
        if exposed and access.get(e.id) in ("read", "control"):
            try:
                item["value"] = reading(state)
            except ValueError:
                item["value"] = "unavailable"
        data["entities"][e.id] = item
    for item in data["sats"].values():
        matches = selectors.get(item["device"], [])
        selector = matches[0] if len(matches) == 1 else None
        options = list(selector.attributes.get("options", [])) if selector else []
        item.update(
            selector=selector.entity_id if selector else None,
            current=selector.state if selector else None,
            options=options,
            ready=item["online"] and "Eddie" in options and selector.state in options
            if selector
            else False,
        )
    return data


class Eddie(conversation.ConversationEntity, conversation.AbstractConversationAgent):
    _attr_name = "Eddie"
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry):
        self.entry = entry
        self._attr_unique_id = entry.entry_id
        self.access = {}
        self.syncing = False
        self.lock = asyncio.Lock()
        self.seen = {}
        self.rooms = None

    @property
    def supported_languages(self):
        return "*"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        conversation.async_set_agent(self.hass, self.entry, self)
        self.rooms = RoomRuntime(self, snapshot, call)
        self.rooms.start()
        self.async_on_remove(
            async_track_time_interval(self.hass, self.sync, timedelta(seconds=25))
        )
        self.entry.async_create_background_task(
            self.hass, self.sync(None), "Eddie inventory"
        )

    async def async_will_remove_from_hass(self):
        if self.rooms:
            self.rooms.close()
        conversation.async_unset_agent(self.hass, self.entry)
        await super().async_will_remove_from_hass()

    def room_pipeline_ready(self):
        found = [
            p for p in pipeline.async_get_pipelines(self.hass) if p.name == "Eddie"
        ]
        return (
            len(found) == 1
            and found[0].conversation_engine == self.entity_id
            and not found[0].prefer_local_intents
        )

    async def sync(self, now):
        if self.syncing:
            return
        self.syncing = True
        try:
            h = self.hass
            data = snapshot(h, self.access)
            if self.rooms:
                data["room_status"] = self.rooms.status.copy()
            found = [p for p in pipeline.async_get_pipelines(h) if p.name == "Eddie"]
            good = (
                len(found) == 1
                and found[0].conversation_engine == self.entity_id
                and not found[0].prefer_local_intents
            )
            data["pipeline"] = (
                "Ready"
                if good
                else (
                    "Name conflict or local bypass enabled"
                    if found
                    else "Not configured"
                )
            )
            if not good:
                for item in data["sats"].values():
                    item["ready"] = False
            reply = await call(h, self.entry.data, "sync", **data)
            self.access = reply["access"]
            if self.rooms:
                self.rooms.apply_sync(reply, data, good)
            if not found and reply["pipeline"]:
                stt, tts = reply["pipeline"]
                if stt in data["stt"] and tts in data["tts"]:
                    p = await pipeline.async_create_default_pipeline(
                        h, stt, tts, "Eddie"
                    )
                    if p:
                        await pipeline.async_update_pipeline(
                            h,
                            p,
                            conversation_engine=self.entity_id,
                            prefer_local_intents=False,
                        )
            if good:
                for key, value in reply["changes"].items():
                    item = data["sats"].get(key)
                    if item and item["ready"] and value in item["options"]:
                        current = h.states.get(item["selector"])
                        if current and current.state == item["current"]:
                            await h.services.async_call(
                                "select",
                                "select_option",
                                {"entity_id": item["selector"], "option": value},
                                blocking=True,
                            )
        except Exception:
            self.access = {}
            if self.rooms:
                self.rooms.apply_sync({}, {}, False)
        finally:
            self.syncing = False

    async def _async_handle_message(self, user_input, chat_log):
        response = intent.IntentResponse(language=user_input.language)
        cid = chat_log.conversation_id
        text = user_input.text.strip()
        normalized = command_text(text).lower()
        if self.rooms:
            self.rooms.cancel_music(normalized)
        end = normalized in (
            "stop",
            "goodbye",
            "never mind",
            "end conversation",
        )
        try:
            origin = hashlib.sha256(
                str(
                    (
                        user_input.context.user_id,
                        user_input.device_id,
                        user_input.satellite_id,
                    )
                ).encode()
            ).hexdigest()
            # Serialize only the local decision and execution; Gemini requests never
            # hold this lock. Fresh permissions are obtained once, after acquiring it.
            async with self.lock:
                permissions = await call(self.hass, self.entry.data, "permissions")
                access = (
                    permissions["access"]
                    if self.entry.options.get("local", True)
                    else {}
                )
                inventory = snapshot(self.hass, {})
                items = inventory["entities"]
                area = originating_area(
                    inventory["sats"], user_input.device_id, user_input.satellite_id
                )
                metric = local_metric(text)
                shortcut = (
                    None if metric else resolve(text, permissions.get("phrases", {}))
                )
                tv = None
                if shortcut:
                    kind, value = shortcut
                    if self.rooms and kind in ("tv", "media"):
                        self.rooms.cancel_music()
                    if kind == "metric":
                        metric = value
                    elif kind == "tv":
                        tv = tv_target(items, access, area, value)
                text_for_route = (
                    shortcut[1] if shortcut and shortcut[0] == "media" else text
                )
                music = (
                    None
                    if metric or tv
                    else route_music(text_for_route, items, access, area)
                )
                actions = (
                    []
                    if music or metric or tv
                    else parse(text_for_route, items, access, area)
                )
                if normalized == "stop" and access:

                    def media_state(entity_id):
                        state = self.hass.states.get(entity_id)
                        return state.state if state else None

                    actions = bare_stop(items, access, area, media_state)
                if metric:

                    def local_lookup(label):
                        key = permissions["mapping"][label]
                        if access.get(key) != "read":
                            raise ValueError()
                        entity = validate(items[key], "read", "read", {})
                        if not async_should_expose(self.hass, "conversation", entity):
                            raise ValueError()
                        return self.hass.states.get(entity)

                    answer = monitor(
                        metric, local_lookup, permissions.get("capacity", 0)
                    )
                if self.rooms and (
                    music
                    or tv
                    or any(
                        items[key]["id"].startswith("media_player.")
                        and action != "read"
                        for key, action in actions
                    )
                ):
                    self.rooms.cancel_music()
                if music or actions or tv:
                    request = (origin, user_input.context.id, text)
                    if request in self.seen:
                        raise ValueError()
                    self.seen[request] = True
                    if len(self.seen) > 256:
                        self.seen.pop(next(iter(self.seen)))
                    answers = []
                    if tv:
                        key, (service, args, feature, reply) = tv
                        item = items[key]
                        entity = item["id"]
                        current = self.hass.states.get(entity)
                        entry = entity_registry.async_get(self.hass).async_get(entity)
                        if (
                            not entry
                            or entry.id != key
                            or entry.platform != item["platform"]
                            or not current
                            or current.state in ("unavailable", "unknown")
                            or not async_should_expose(
                                self.hass, "conversation", entity
                            )
                            or not current.attributes.get("supported_features", 0)
                            & getattr(MediaPlayerEntityFeature, feature)
                            or not self.hass.services.has_service(
                                "media_player", service
                            )
                        ):
                            raise ValueError()
                        await self.hass.services.async_call(
                            "media_player",
                            service,
                            {"entity_id": entity, **args},
                            blocking=True,
                            context=user_input.context,
                        )
                        answers.append(reply)
                    if music:
                        key, args = music
                        entity = validate_music(items[key], access.get(key), args)
                        state = self.hass.states.get(entity)
                        entry = entity_registry.async_get(self.hass).async_get(entity)
                        if (
                            not entry
                            or entry.id != key
                            or entry.platform != "music_assistant"
                            or not state
                            or state.state in ("unavailable", "unknown")
                            or not async_should_expose(
                                self.hass, "conversation", entity
                            )
                            or not self.hass.services.has_service(
                                "music_assistant", "play_media"
                            )
                        ):
                            raise ValueError()
                        await self.hass.services.async_call(
                            "music_assistant",
                            "play_media",
                            {"entity_id": entity, **args},
                            blocking=True,
                            context=user_input.context,
                        )
                        answers.append(
                            spoken_confirmation(
                                "music_request",
                                state.name,
                                items[key].get("area_id"),
                                area,
                            )
                        )
                    for key, action in actions:
                        item = items[key]
                        entity = validate(item, access.get(key), action, {})
                        state = self.hass.states.get(entity)
                        entry = entity_registry.async_get(self.hass).async_get(entity)
                        if (
                            not entry
                            or entry.id != key
                            or not state
                            or not async_should_expose(
                                self.hass, "conversation", entity
                            )
                        ):
                            raise ValueError()
                        if action == "read":
                            answers.append(state.name + ": " + reading(state))
                        else:
                            if state.state in ("unavailable", "unknown"):
                                raise ValueError()
                            if action == "media_stop" and (
                                entry.platform != "music_assistant"
                                or not self.hass.services.has_service(
                                    "media_player", "media_stop"
                                )
                                or (
                                    normalized == "stop"
                                    and state.state
                                    not in ("playing", "paused", "buffering")
                                )
                            ):
                                raise ValueError()
                            await self.hass.services.async_call(
                                state.domain,
                                action,
                                {"entity_id": entity},
                                blocking=True,
                                context=user_input.context,
                            )
                            answers.append(
                                spoken_confirmation(
                                    action, state.name, item.get("area_id"), area
                                )
                            )
                    answer = ". ".join(answers)
            if not metric and not music and not actions and not tv:
                result = await call(
                    self.hass,
                    self.entry.data,
                    "conversation",
                    text=text,
                    session=cid,
                    origin=origin,
                    end=end,
                    local=bool(access),
                )
                answer = result.get("text") or result.get(
                    "error", "Eddie is unavailable."
                )
                if "metrics" in result:
                    current = await call(self.hass, self.entry.data, "permissions")
                    fresh = snapshot(self.hass, {})["entities"]

                    def lookup(label):
                        key = current["mapping"][label]
                        if not access or current["access"].get(key) != "read":
                            raise ValueError()
                        entity = validate(fresh[key], "read", "read", {})
                        return self.hass.states.get(entity)

                    answer = ". ".join(
                        monitor(m, lookup, current["capacity"])
                        for m in result["metrics"]
                    )
        except ValueError:
            answer = "I couldn't verify the device or permission. Please check the current state."
        except Exception:
            answer = (
                "Eddie couldn't complete that request. Check the app and device status."
            )
        response.async_set_speech(answer)
        return conversation.ConversationResult(
            response,
            conversation_id=cid,
            continue_conversation=not end and answer.endswith("?"),
        )
