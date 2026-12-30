"""Conversation agent that passes everything to another agent (Gemini) and, when that agent fails,
says a plain sentence instead of reading its technical error aloud.

Configured in YAML (homeassistant/packages/voice_assistant.yaml); chosen as the conversation agent in
Settings > Voice assistants. The technical error goes to the Home Assistant log.
"""
import logging

import voluptuous as vol

from homeassistant.components import conversation
from homeassistant.components.conversation.const import DATA_COMPONENT
from homeassistant.helpers import config_validation as cv, intent

DOMAIN = "friendly_assist"
_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required("name"): cv.string,
                vol.Required("agent"): cv.entity_id,
                vol.Required("error_message"): cv.string,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass, config):
    """Add the agent described in the YAML configuration."""
    if conf := config.get(DOMAIN):
        await hass.data[DATA_COMPONENT].async_add_entities(
            [FriendlyAgent(conf["name"], conf["agent"], conf["error_message"])]
        )
    return True


class FriendlyAgent(conversation.ConversationEntity):
    """Same answers as the target agent, except for its errors."""

    _attr_supports_streaming = True
    # As for the target: tells the voice pipeline that this agent can control the house.
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, name, target, error_message):
        self._attr_name = name
        self._attr_unique_id = DOMAIN
        self.entity_id = f"conversation.{DOMAIN}"
        self._target = target
        self._error_message = error_message

    @property
    def supported_languages(self):
        return "*"

    async def async_prepare(self, language=None):
        """Let the target load what it needs; a missing target is reported when it's used."""
        if language and conversation.async_get_agent_info(self.hass, self._target):
            await conversation.async_prepare_agent(self.hass, self._target, language)

    async def _async_handle_message(self, user_input, chat_log):
        """The target joins the open chat log (same conversation ID), so it keeps the history."""
        response = None
        try:
            result = await conversation.async_converse(
                self.hass,
                user_input.text,
                chat_log.conversation_id,
                user_input.context,
                language=user_input.language,
                agent_id=self._target,
                device_id=user_input.device_id,
                satellite_id=user_input.satellite_id,
                extra_system_prompt=user_input.extra_system_prompt,
            )
            response = result.response
            if response.response_type != intent.IntentResponseType.ERROR:
                return result
            _LOGGER.warning("%s failed: %s", self._target, response.speech.get("plain", {}).get("speech"))
        except Exception:
            _LOGGER.exception("%s failed", self._target)

        friendly = intent.IntentResponse(language=user_input.language)
        friendly.async_set_error(
            (response and response.error_code) or intent.IntentResponseErrorCode.UNKNOWN, self._error_message
        )
        return conversation.ConversationResult(
            response=friendly, conversation_id=chat_log.conversation_id
        )
