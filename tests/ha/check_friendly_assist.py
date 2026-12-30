"""Checks friendly_assist on real Home Assistant code, with a temporary config folder and a fake Gemini.

Needs Home Assistant, so it runs in the container (scripts/deploy.sh ha does it before installing):
the folder holding this file must also hold friendly_assist/. Prints ALL OK.
"""
import asyncio
import logging
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import friendly_assist as fa
from homeassistant import core, loader
from homeassistant.components import conversation
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import chat_session, entity_component, llm
from homeassistant.components.conversation.const import DATA_COMPONENT
MSG = "Désolé, test."
async def main():
    from homeassistant import bootstrap, config_entries
    hass = core.HomeAssistant(tempfile.mkdtemp()); loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await bootstrap.async_load_base_functionality(hass)
    hass.data[DATA_COMPONENT] = entity_component.EntityComponent(logging.getLogger("c"), "conversation", hass)
    class Fake(conversation.ConversationEntity):
        _attr_name = "Fake"; entity_id = "conversation.fake"; supported_languages = "*"
        async def _async_handle_message(self, ui, log):
            if ui.text == "503": raise HomeAssistantError("Sorry, I had a problem getting a response from Google Generative AI.: high demand")
            if ui.text == "bug": raise RuntimeError("boom")
            if ui.text.startswith("action"):
                call = llm.ToolInput(tool_name="lms_play", tool_args={}, id="t1")
                log.content.append(conversation.AssistantContent(agent_id=self.entity_id, tool_calls=[call]))
                if ui.text != "action sans reponse":
                    data = {"success": True, "result": {"resultat": {"ok": True, "say": "Je mets FIP."}}}
                    log.content.append(conversation.ToolResultContent(agent_id=self.entity_id, tool_call_id="t1", tool_name="lms_play", result=llm.ToolResult(data=data)))
                raise HomeAssistantError("503 after the action")
            log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=self.entity_id, content=f"vu {len(log.content)} : {ui.text} ?"))
            return conversation.async_get_result_from_chat_log(ui, log)
    class Backup(conversation.ConversationEntity):
        _attr_name = "Backup"; entity_id = "conversation.backup"; supported_languages = "*"
        asked = []
        async def _async_handle_message(self, ui, log):
            self.asked.append(ui.text)
            if ui.text.endswith("bis"): raise HomeAssistantError("429 quota")
            assert not any("high demand" in (c.content or "") for c in log.content if c.role in ("user", "assistant"))
            assert [c.role for c in log.content[-1:]] == ["user"]
            log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=self.entity_id, content=f"secours : {ui.text}"))
            return conversation.async_get_result_from_chat_log(ui, log)
    await hass.data[DATA_COMPONENT].async_add_entities([Fake()])
    conf = fa.CONFIG_SCHEMA({"friendly_assist": {"name": "T", "agents": ["conversation.fake", "conversation.backup"], "error_message": MSG}})
    assert await fa.async_setup(hass, conf)
    cid = None
    async def say(text, agent="conversation.friendly_assist"):
        nonlocal cid
        r = await conversation.async_converse(hass, text, cid, core.Context(), "fr", agent)
        cid = r.conversation_id
        print(f"{text!r:12} -> {r.response.speech['plain']['speech']!r} type={r.response.response_type} continue={r.continue_conversation} id={cid[-4:]}")
        return r.response.speech["plain"]["speech"]
    # 1. The backup doesn't exist yet: skipped
    a = await say("bonjour"); assert "bonjour" in a
    assert await say("503") == MSG
    assert await say("bug") == MSG
    b = await say("encore"); assert "encore" in b
    # As the voice pipeline does: chat log already open around the call
    cx = core.Context()
    with chat_session.async_get_chat_session(hass, cid, context=cx) as ses:
        ui = conversation.ConversationInput(text="503", context=cx, conversation_id=ses.conversation_id, device_id=None, satellite_id=None, language="fr", agent_id="conversation.friendly_assist")
        with conversation.async_get_chat_log(hass, ses, ui) as log:
            assert await say("503") == MSG
            print("log roles", [c.role for c in log.content])
    assert "apres" in await say("apres")
    assert await say("action") == "Je mets FIP."  # what the tool did, not an apology
    assert await say("action sans reponse") == MSG
    # 2. With a backup, in a new conversation
    await hass.data[DATA_COMPONENT].async_add_entities([Backup()]); cid = None
    assert "bonjour" in await say("bonjour"); assert Backup.asked == []
    assert await say("503") == "secours : 503"
    assert await say("bug") == "secours : bug"
    assert "encore" in await say("encore")
    Backup.asked.clear()
    assert await say("action") == "Je mets FIP."
    assert await say("action sans reponse") == MSG
    assert Backup.asked == []  # an action is never done twice
    hass.states.async_remove("conversation.fake"); await hass.data[DATA_COMPONENT].async_remove_entity("conversation.fake")
    assert await say("absent") == "secours : absent"
    assert await say("les deux bis") == MSG
    print("direct features", hass.states.get("conversation.friendly_assist").attributes)
    print("ALL OK")
    await hass.async_stop(force=True)
asyncio.run(main())
