"""Conversation agent that passes everything to another agent (Gemini) and, when that agent fails,
tries the next one in the list. If none can answer, it says a plain sentence instead of reading a
technical error aloud.

An action is never done twice: once a tool has been called, no other agent is tried, and the tool's
own ready-made sentence ("say", from lms-tools) is spoken instead of the missing answer.

Speech recognition works the same way (speech.py), on one recording of what was said.

Configured in YAML (homeassistant/packages/voice_assistant.yaml); chosen as the conversation agent
and the speech recognition in Settings > Voice assistants. Technical errors go to the Home Assistant log.
Agents that don't exist (yet) are skipped.
"""
import logging

import voluptuous as vol

from homeassistant.components import conversation
from homeassistant.components.conversation.const import DATA_COMPONENT
from homeassistant.components.stt.const import DATA_COMPONENT as STT_COMPONENT
from homeassistant.helpers import config_validation as cv, intent

from .speech import NOT_UNDERSTOOD, FriendlySpeechToText

DOMAIN = "friendly_assist"
_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required("name"): cv.string,
                vol.Required("agents"): vol.All(cv.ensure_list, [cv.entity_id], vol.Length(min=1)),
                vol.Required("speech_engines"): vol.All(cv.ensure_list, [cv.entity_id], vol.Length(min=1)),
                vol.Required("error_message"): cv.string,
                vol.Required("not_understood_message"): cv.string,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass, config):
    """Add the agent described in the YAML configuration."""
    if conf := config.get(DOMAIN):
        await hass.data[DATA_COMPONENT].async_add_entities(
            [FriendlyAgent(conf["name"], conf["agents"], conf["error_message"], conf["not_understood_message"])]
        )
        await hass.data[STT_COMPONENT].async_add_entities(
            [FriendlySpeechToText(conf["name"], conf["speech_engines"])]
        )
    return True


class FriendlyAgent(conversation.ConversationEntity):
    """Same answers as the first agent that works."""

    _attr_supports_streaming = True
    # As for the real agents: tells the voice pipeline that this agent can control the house.
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, name, agents, error_message, not_understood_message):
        self._attr_name = name
        self._attr_unique_id = DOMAIN
        self.entity_id = f"conversation.{DOMAIN}"
        self._agents = agents
        self._error_message = error_message
        self._not_understood_message = not_understood_message

    @property
    def supported_languages(self):
        return "*"

    async def async_prepare(self, language=None):
        """Let the agents load what they need."""
        for agent in self._agents:
            if language and conversation.async_get_agent_info(self.hass, agent):
                await conversation.async_prepare_agent(self.hass, agent, language)

    async def _async_handle_message(self, user_input, chat_log):
        """Each agent joins the open chat log (same conversation ID), so they share the history."""
        if user_input.text == NOT_UNDERSTOOD:
            return self._answer(user_input, chat_log, self._not_understood_message)
        start = len(chat_log.content)
        for agent in self._agents:
            if not conversation.async_get_agent_info(self.hass, agent):
                _LOGGER.info("%s doesn't exist, skipped", agent)
                continue
            if result := await self._ask(agent, user_input, chat_log):
                return result
            turn = chat_log.content[start:]
            if any(c.role == "tool_result" or getattr(c, "tool_calls", None) for c in turn):
                if said := _said_by_tools(turn):
                    return self._answer(user_input, chat_log, said)
                break
            del chat_log.content[start:]  # the next agent must not see this failure

        response = intent.IntentResponse(language=user_input.language)
        response.async_set_error(intent.IntentResponseErrorCode.UNKNOWN, self._error_message)
        return conversation.ConversationResult(
            response=response, conversation_id=chat_log.conversation_id
        )

    async def _ask(self, agent, user_input, chat_log):
        """The agent's answer, or None if it failed."""
        try:
            result = await conversation.async_converse(
                self.hass,
                user_input.text,
                chat_log.conversation_id,
                user_input.context,
                language=user_input.language,
                agent_id=agent,
                device_id=user_input.device_id,
                satellite_id=user_input.satellite_id,
                extra_system_prompt=user_input.extra_system_prompt,
            )
        except Exception:
            _LOGGER.exception("%s failed", agent)
            return None
        response = result.response
        if response.response_type != intent.IntentResponseType.ERROR:
            return result
        _LOGGER.warning("%s failed: %s", agent, response.speech.get("plain", {}).get("speech"))
        return None

    @staticmethod
    def _answer(user_input, chat_log, text):
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(text)
        return conversation.ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
            continue_conversation=text.rstrip().endswith("?"),
        )


def _said_by_tools(turn):
    """The last sentence prepared by lms-tools during this turn, if any."""
    for content in reversed(turn):
        if content.role == "tool_result" and (said := _find_say(content.result.data)):
            return said
    return None


def _find_say(data):
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("say"), str) and data["say"]:
        return data["say"]
    return next((said for value in data.values() if (said := _find_say(value))), None)
