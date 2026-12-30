"""Text-to-speech that rewrites the text (spoken.py), then lets the real voice read it."""
from homeassistant.components import tts
from homeassistant.components.tts.const import DATA_COMPONENT
from homeassistant.exceptions import HomeAssistantError

from .spoken import spoken, spoken_stream


class FriendlyVoice(tts.TextToSpeechEntity):
    """Same languages, voices and options as the real engine; defaults while it isn't loaded yet."""

    def __init__(self, name, engine):
        self._attr_name = name
        self._attr_unique_id = "friendly_assist"
        self.entity_id = "tts.friendly_assist"
        self._engine_id = engine

    @property
    def _engine(self):
        return self.hass.data[DATA_COMPONENT].get_entity(self._engine_id)

    def _loaded_engine(self):
        if engine := self._engine:
            return engine
        raise HomeAssistantError(f"{self._engine_id} doesn't exist")

    @property
    def supported_languages(self):
        return self._engine.supported_languages if self._engine else ["fr_FR"]

    @property
    def default_language(self):
        return self._engine.default_language if self._engine else "fr_FR"

    @property
    def supported_options(self):
        return self._engine.supported_options if self._engine else [tts.ATTR_VOICE]

    @property
    def default_options(self):
        return self._engine.default_options if self._engine else None

    def async_get_supported_voices(self, language):
        return self._engine.async_get_supported_voices(language) if self._engine else None

    def async_supports_streaming_input(self):
        return self._engine.async_supports_streaming_input() if self._engine else True

    async def async_get_tts_audio(self, message, language, options):
        return await self._loaded_engine().async_internal_get_tts_audio(spoken(message), language, options)

    async def async_stream_tts_audio(self, request):
        return await self._loaded_engine().internal_async_stream_tts_audio(
            tts.TTSAudioRequest(request.language, request.options, spoken_stream(request.message_gen))
        )
