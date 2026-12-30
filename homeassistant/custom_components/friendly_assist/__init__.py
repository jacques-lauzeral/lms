"""Conversation agent that passes everything to another agent (Gemini) and, when that agent fails,
tries the next one in the list. An agent that gives no sign of life for a few seconds is dropped the
same way. If none can answer, it says a plain sentence instead of reading a
technical error aloud.

An action is never done twice: once a tool has been called, no other agent is tried, and the tool's
own ready-made sentence ("say", from lms-tools) is spoken instead of the missing answer. That sentence
is also spoken at once after a simple "play" or "control", without waiting for the AI to repeat it.

Speech recognition works the same way (speech.py), on one recording of what was said. The voice
(voice.py) rewrites times and the like before the real one reads them.

Configured in YAML (homeassistant/packages/voice_assistant.yaml); chosen as the conversation agent,
the speech recognition and the voice in Settings > Voice assistants. Technical errors go to the Home Assistant log.
Agents that don't exist (yet) are skipped.
"""
import asyncio
import logging
import re

import voluptuous as vol

from homeassistant.components import conversation
from homeassistant.components.conversation.const import DATA_COMPONENT
from homeassistant.components.stt.const import DATA_COMPONENT as STT_COMPONENT
from homeassistant.components.tts.const import DATA_COMPONENT as TTS_COMPONENT
from homeassistant.helpers import config_validation as cv, intent

from .acknowledge import Acknowledger
from .speech import NOT_UNDERSTOOD, FriendlySpeechToText
from .voice import FriendlyVoice

DOMAIN = "friendly_assist"
_LOGGER = logging.getLogger(__name__)

# Tools whose sentence is the whole answer. The others (search, history...) may be a first step.
FINAL_TOOLS = ("lms_play", "lms_control")
# « Mets France Inter et baisse le son »: the AI may do these one after the other, so let it finish.
SEVERAL_REQUESTS = re.compile(r"\b(et|puis|ensuite|après|aussi)\b|[,;]", re.IGNORECASE)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required("name"): cv.string,
                vol.Required("agents"): vol.All(cv.ensure_list, [cv.entity_id], vol.Length(min=1)),
                # Seconds without any sign of life before the next agent is asked instead.
                vol.Optional("agent_patience", default=5): vol.Coerce(float),
                vol.Required("speech_engines"): vol.All(cv.ensure_list, [cv.entity_id], vol.Length(min=1)),
                # Seconds after the end of the sentence before the next engine is asked as well.
                vol.Optional("speech_patience", default=2): vol.Coerce(float),
                vol.Required("voice_engine"): cv.entity_id,
                vol.Optional("acknowledge"): vol.Schema(
                    {
                        vol.Required("after"): vol.Coerce(float),
                        vol.Required("message"): cv.string,
                        vol.Required("tts_engine"): cv.entity_id,
                        vol.Required("language"): cv.string,
                        vol.Required("voice"): cv.string,
                    }
                ),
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
        acknowledger = Acknowledger(conf["acknowledge"]) if "acknowledge" in conf else None
        await hass.data[DATA_COMPONENT].async_add_entities(
            [
                FriendlyAgent(
                    conf["name"],
                    conf["agents"],
                    conf["agent_patience"],
                    conf["error_message"],
                    conf["not_understood_message"],
                    acknowledger,
                )
            ]
        )
        await hass.data[STT_COMPONENT].async_add_entities(
            [
                FriendlySpeechToText(
                    conf["name"],
                    conf["speech_engines"],
                    conf["speech_patience"],
                    acknowledger,
                )
            ]
        )
        await hass.data[TTS_COMPONENT].async_add_entities([FriendlyVoice(conf["name"], conf["voice_engine"])])
    return True


class FriendlyAgent(conversation.ConversationEntity):
    """Same answers as the first agent that works."""

    _attr_supports_streaming = True
    # As for the real agents: tells the voice pipeline that this agent can control the house.
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, name, agents, patience, error_message, not_understood_message, acknowledger):
        self._attr_name = name
        self._attr_unique_id = DOMAIN
        self.entity_id = f"conversation.{DOMAIN}"
        self._agents = agents
        self._patience = patience
        self._error_message = error_message
        self._not_understood_message = not_understood_message
        self._acknowledger = acknowledger

    @property
    def supported_languages(self):
        return "*"

    async def async_prepare(self, language=None):
        """Let the agents load what they need."""
        for agent in self._agents:
            if language and conversation.async_get_agent_info(self.hass, agent):
                await conversation.async_prepare_agent(self.hass, agent, language)

    async def _async_handle_message(self, user_input, chat_log):
        try:
            return await self._first_answer(user_input, chat_log)
        finally:
            self._answer_begins()

    def _answer_begins(self):
        if self._acknowledger:
            self._acknowledger.answer_begins()

    async def _first_answer(self, user_input, chat_log):
        """Each agent joins the open chat log (same conversation ID), so they share the history."""
        if user_input.text == NOT_UNDERSTOOD:
            return self._answer(user_input, chat_log, self._not_understood_message)
        start = len(chat_log.content)
        agents = [a for a in self._agents if conversation.async_get_agent_info(self.hass, a)]
        if missing := set(self._agents) - set(agents):
            _LOGGER.info("%s: no such agent, skipped", ", ".join(sorted(missing)))
        for agent in agents:
            patience = None if agent == agents[-1] else self._patience  # nobody left to ask: wait
            if result := await self._ask(agent, user_input, chat_log, start, patience):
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

    async def _ask(self, agent, user_input, chat_log, start, patience):
        """The agent's answer, or None if it failed or did nothing for too long."""
        began = self.hass.loop.time()
        activity = _Activity(chat_log, self.hass.loop.time, self._answer_begins)
        single = not SEVERAL_REQUESTS.search(user_input.text)
        # Same context, so the agent joins the open chat log.
        task = self.hass.async_create_task(
            conversation.async_converse(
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
        )
        try:
            while not (await asyncio.wait({task}, timeout=0.05))[0]:
                if single and (said := _final_sentence(chat_log.content[start:])):
                    task.cancel()
                    await asyncio.wait({task}, timeout=1)
                    _LOGGER.info("answer: %s in %.1f s, tool's sentence", agent, self.hass.loop.time() - began)
                    return self._answer(user_input, chat_log, said)
                # Not a word nor a tool so far, and no await before cancel(): it can't start one now.
                silent = not activity.seen and len(chat_log.content) == start
                if silent and patience is not None and self.hass.loop.time() - began > patience:
                    task.cancel()
                    await asyncio.wait({task})  # really stopped before another agent is asked
                    _LOGGER.warning("%s did nothing for %.1f s, dropped", agent, self.hass.loop.time() - began)
                    return None
            result = await task
            _LOGGER.info("answer: %s in %.1f s", agent, self.hass.loop.time() - began)
        except Exception:
            _LOGGER.exception("%s failed", agent)
            return None
        finally:
            task.cancel()
            activity.stop()
        response = result.response
        if response.response_type != intent.IntentResponseType.ERROR:
            return result
        _LOGGER.warning("%s failed: %s", agent, response.speech.get("plain", {}).get("speech"))
        return None

    def _answer(self, user_input, chat_log, text):
        self._answer_begins()
        content = conversation.AssistantContent(agent_id=user_input.agent_id, content=text)
        chat_log.async_add_assistant_content_without_tools(content)
        if chat_log.delta_listener:  # the voice may already be speaking the beginning of an answer
            chat_log.delta_listener(chat_log, {"role": "assistant"})
            chat_log.delta_listener(chat_log, {"content": text})
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(text)
        return conversation.ConversationResult(
            response=response,
            conversation_id=chat_log.conversation_id,
            continue_conversation=text.rstrip().endswith("?"),
        )


class _Activity:
    """Notices anything an agent says or does, as it happens, and logs the time taken by each tool.

    Home Assistant starts a tool as soon as the agent asks for it, before the chat log shows it; the
    chat log's listener (the voice, if any) is told at that moment, so this listens in its place.
    """

    def __init__(self, chat_log, clock, on_words):
        self.seen = False
        self._chat_log = chat_log
        self._clock = clock
        self._on_words = on_words
        self._tools = {}
        self._listener = chat_log.delta_listener
        chat_log.delta_listener = self._heard

    def stop(self):
        self._chat_log.delta_listener = self._listener

    def _heard(self, chat_log, delta):
        self.seen = True
        if delta.get("role") != "tool_result" and delta.get("content"):
            self._on_words()  # before the voice hears them
        for call in delta.get("tool_calls") or []:
            self._tools[call.id] = self._clock()
        if (began := self._tools.pop(delta.get("tool_call_id"), None)) is not None:
            _LOGGER.info("tool: %s in %.1f s", delta.get("tool_name"), self._clock() - began)
        if self._listener:
            self._listener(chat_log, delta)


def _final_sentence(turn):
    """The tool's sentence, once every action asked for has succeeded and nothing else is expected."""
    calls = [call for c in turn for call in getattr(c, "tool_calls", None) or []]
    results = {c.tool_call_id: c.result.data for c in turn if c.role == "tool_result"}
    if not calls or any(call.id not in results for call in calls):
        return None
    sentences = []
    for call in calls:
        answer = _find_answer(results[call.id])
        if not call.tool_name.endswith(FINAL_TOOLS) or not answer or not answer.get("ok"):
            return None
        sentences.append(answer["say"])
    return " ".join(dict.fromkeys(sentences))


def _said_by_tools(turn):
    """The last sentence prepared by lms-tools during this turn, if any."""
    for content in reversed(turn):
        if content.role == "tool_result" and (answer := _find_answer(content.result.data)):
            return answer["say"]
    return None


def _find_answer(data):
    """lms-tools' answer ({"ok", "say", ...}) inside what Home Assistant wraps around it."""
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("say"), str) and data["say"]:
        return data
    return next((found for value in data.values() if (found := _find_answer(value))), None)
