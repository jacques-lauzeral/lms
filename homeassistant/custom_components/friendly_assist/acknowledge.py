"""A short spoken « un instant » on the voice device when an answer is slow to come."""
import asyncio
import logging

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

_LOGGER = logging.getLogger(__name__)
WAITING = ("listening", "processing")  # states of a voice device that hasn't started answering


class Acknowledger:
    def __init__(self, conf):
        self._after = conf["after"]
        self._speech = {
            "entity_id": conf["tts_engine"],
            "message": conf["message"],
            "language": conf["language"],
            "options": {"voice": conf["voice"]},
            "cache": True,
        }
        self._task = None

    def speech_ended(self, hass):
        """Start waiting. Nothing to do for the phone: only voice devices are ever « listening »."""
        self.answer_begins()
        listening = [s.entity_id for s in hass.states.async_all("assist_satellite") if s.state == "listening"]
        if len(listening) == 1:
            self._task = hass.async_create_background_task(
                self._speak_if_slow(hass, listening[0]), "friendly_assist acknowledgement"
            )

    def answer_begins(self):
        """Too late for « un instant »: sent now, it would replace the answer on the device.

        The device's state isn't enough: it stays « processing » while a long answer starts being spoken.
        """
        if self._task:
            self._task.cancel()
            self._task = None

    async def _speak_if_slow(self, hass, satellite):
        def changed(event):  # for Home Assistant's own answers, which don't go through our agent
            new = event.data["new_state"]
            if not new or new.state not in WAITING:
                task.cancel()

        task = asyncio.current_task()
        stop = async_track_state_change_event(hass, satellite, callback(changed))
        try:
            await asyncio.sleep(self._after)
            await self._speak(hass, satellite)
        finally:
            stop()

    async def _speak(self, hass, satellite):
        state = hass.states.get(satellite)
        if not state or state.state not in WAITING:
            return
        registry = er.async_get(hass)
        entry = registry.async_get(satellite)
        player = next(
            (
                e.entity_id
                for e in er.async_entries_for_device(registry, entry.device_id)
                if e.domain == "media_player"
            ),
            None,
        ) if entry and entry.device_id else None
        if not player:
            return
        try:
            # Not assist_satellite.announce: it would interrupt the request being processed.
            await hass.services.async_call(
                "tts", "speak", {**self._speech, "media_player_entity_id": player}, blocking=True
            )
            _LOGGER.info("acknowledged after %.1f s", self._after)
        except Exception:
            _LOGGER.exception("acknowledgement failed")
