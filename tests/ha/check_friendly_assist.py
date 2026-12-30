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
from homeassistant.helpers import chat_session, entity_component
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
            log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=self.entity_id, content=f"vu {len(log.content)} : {ui.text} ?"))
            return conversation.async_get_result_from_chat_log(ui, log)
    await hass.data[DATA_COMPONENT].async_add_entities([Fake()])
    conf = fa.CONFIG_SCHEMA({"friendly_assist": {"name": "T", "agent": "conversation.fake", "error_message": MSG}})
    assert await fa.async_setup(hass, conf)
    cid = None
    async def say(text, agent="conversation.friendly_assist"):
        nonlocal cid
        r = await conversation.async_converse(hass, text, cid, core.Context(), "fr", agent)
        cid = r.conversation_id
        print(f"{text!r:12} -> {r.response.speech['plain']['speech']!r} type={r.response.response_type} continue={r.continue_conversation} id={cid[-4:]}")
        return r.response.speech["plain"]["speech"]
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
    hass.states.async_remove("conversation.fake"); await hass.data[DATA_COMPONENT].async_remove_entity("conversation.fake")
    assert await say("absent") == MSG
    print("direct features", hass.states.get("conversation.friendly_assist").attributes)
    print("ALL OK")
    await hass.async_stop(force=True)
asyncio.run(main())
