"""Speech recognition that tries several engines on the same recording."""
import asyncio
import logging

from homeassistant.components import stt

_LOGGER = logging.getLogger(__name__)

# Sent to the conversation agent when no engine understood: Home Assistant would otherwise stop there
# without a word. FriendlyAgent answers it with a plain sentence. Visible in the phone app.
NOT_UNDERSTOOD = "(parole non comprise)"


class FriendlySpeechToText(stt.SpeechToTextEntity):
    """Text from the first engine that understands. Engines that don't exist (yet) are skipped.

    The next engine is asked when one fails, or as well when it's slow: the first answer wins.
    """

    def __init__(self, name, engines, patience, acknowledger):
        self._attr_name = name
        self._attr_unique_id = "friendly_assist"
        self.entity_id = "stt.friendly_assist"
        self._engines = engines
        self._patience = patience
        self._acknowledger = acknowledger

    def _available(self):
        found = ((e, stt.async_get_speech_to_text_entity(self.hass, e)) for e in self._engines)
        return [(entity_id, entity) for entity_id, entity in found if entity]

    def _capability(self, name, default):
        """Same capabilities as the first engine; defaults while it isn't loaded yet."""
        available = self._available()
        return getattr(available[0][1], name) if available else default

    @property
    def supported_languages(self):
        return self._capability("supported_languages", ["fr-FR", "fr-BE"])

    @property
    def supported_formats(self):
        return self._capability("supported_formats", [stt.AudioFormats.WAV])

    @property
    def supported_codecs(self):
        return self._capability("supported_codecs", [stt.AudioCodecs.PCM])

    @property
    def supported_bit_rates(self):
        return self._capability("supported_bit_rates", [stt.AudioBitRates.BITRATE_16])

    @property
    def supported_sample_rates(self):
        return self._capability("supported_sample_rates", [stt.AudioSampleRates.SAMPLERATE_16000])

    @property
    def supported_channels(self):
        return self._capability("supported_channels", [stt.AudioChannels.CHANNEL_MONO])

    async def async_process_audio_stream(self, metadata, stream):
        chunks = [chunk async for chunk in stream]  # Gemini needs the whole recording anyway
        start = self.hass.loop.time()
        if self._acknowledger:
            self._acknowledger.speech_ended(self.hass)
        waiting = self._available()
        running = {}
        try:
            while waiting or running:
                if waiting:
                    entity_id, engine = waiting.pop(0)
                    task = self.hass.async_create_task(self._listen(entity_id, engine, metadata, chunks))
                    running[task] = entity_id
                done, _ = await asyncio.wait(
                    running,
                    timeout=self._patience if waiting else None,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in done:
                    entity_id = running.pop(task)
                    if text := task.result():
                        _LOGGER.info("speech: %s in %.1f s", entity_id, self.hass.loop.time() - start)
                        return stt.SpeechResult(text, stt.SpeechResultState.SUCCESS)
        finally:
            for task in running:
                task.cancel()
        _LOGGER.info("speech: nothing understood in %.1f s", self.hass.loop.time() - start)
        return stt.SpeechResult(NOT_UNDERSTOOD, stt.SpeechResultState.SUCCESS)

    @staticmethod
    async def _listen(entity_id, engine, metadata, chunks):
        """The text this engine understood, or None."""

        async def recording():
            for chunk in chunks:
                yield chunk

        if not engine.check_metadata(metadata):
            _LOGGER.warning("%s doesn't support this audio or language, skipped", entity_id)
            return None
        try:
            result = await engine.internal_async_process_audio_stream(metadata, recording())
        except Exception:
            _LOGGER.exception("%s failed", entity_id)
            return None
        if result.result == stt.SpeechResultState.SUCCESS and (result.text or "").strip():
            return result.text
        _LOGGER.warning("%s failed or heard nothing", entity_id)
        return None
