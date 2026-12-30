"""Speech recognition that tries several engines on the same recording."""
import logging

from homeassistant.components import stt

_LOGGER = logging.getLogger(__name__)

# Sent to the conversation agent when no engine understood: Home Assistant would otherwise stop there
# without a word. FriendlyAgent answers it with a plain sentence. Visible in the phone app.
NOT_UNDERSTOOD = "(parole non comprise)"


class Recording:
    """Keeps the audio while the first engine receives it live, to give it again to the next ones."""

    def __init__(self, stream):
        self._live = aiter(stream)
        self._chunks = []
        self.error = None  # the microphone stream itself failed: no engine can help

    async def play(self):
        for chunk in list(self._chunks):
            yield chunk
        while True:  # the rest, if the previous engine failed before the end
            try:
                chunk = await anext(self._live)
            except StopAsyncIteration:
                return
            except Exception as err:
                self.error = err
                raise
            self._chunks.append(chunk)
            yield chunk


class FriendlySpeechToText(stt.SpeechToTextEntity):
    """Text from the first engine that understands. Engines that don't exist (yet) are skipped."""

    def __init__(self, name, engines):
        self._attr_name = name
        self._attr_unique_id = "friendly_assist"
        self.entity_id = "stt.friendly_assist"
        self._engines = engines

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
        recording, failed = Recording(stream), False
        for entity_id, engine in self._available():
            if not engine.check_metadata(metadata):
                _LOGGER.warning("%s doesn't support this audio or language, skipped", entity_id)
                continue
            try:
                result = await engine.internal_async_process_audio_stream(metadata, recording.play())
            except Exception:
                if recording.error:
                    raise
                _LOGGER.exception("%s failed", entity_id)
            else:
                if result.result == stt.SpeechResultState.SUCCESS and (result.text or "").strip():
                    if failed:
                        _LOGGER.warning("%s understood after a failure", entity_id)
                    return result
                _LOGGER.warning("%s failed or heard nothing", entity_id)
            failed = True
        return stt.SpeechResult(NOT_UNDERSTOOD, stt.SpeechResultState.SUCCESS)
