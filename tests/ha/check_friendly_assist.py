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
from homeassistant import config_entries, core, loader
from homeassistant.components import conversation, stt, tts
from homeassistant.components.stt.const import DATA_COMPONENT as STT_COMPONENT
from homeassistant.components.tts.const import DATA_COMPONENT as TTS_COMPONENT
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import chat_session, entity_component, llm
from homeassistant.components.conversation.const import DATA_COMPONENT
MSG = "Désolé, test."
UNCLEAR = "Pas compris, test."
class Ear(stt.SpeechToTextEntity):
    """Fake engine: "ok", "503" (error result), "empty", "bug" (after the first chunk) or "bad" (language)."""
    supported_formats = [stt.AudioFormats.WAV]; supported_codecs = [stt.AudioCodecs.PCM]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]; supported_channels = [stt.AudioChannels.CHANNEL_MONO]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    def __init__(self, name): self._attr_name = name; self.entity_id = f"stt.{name}"; self.mode = "ok"; self.heard = None
    @property
    def supported_languages(self): return ["en-US"] if self.mode == "bad" else ["fr-FR"]
    async def async_process_audio_stream(self, metadata, stream):
        self.heard = b""
        async for chunk in stream:
            self.heard += chunk
            if self.mode == "slow": await asyncio.sleep(0.3)
            if self.mode == "bug": raise RuntimeError("boom")
        if self.mode == "503": return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        return stt.SpeechResult("" if self.mode == "empty" else f"{self._attr_name}:{self.heard.decode()}", stt.SpeechResultState.SUCCESS)
async def check_speech(hass):
    one, two = Ear("un"), Ear("deux")
    meta = stt.SpeechMetadata(language="fr-FR", format=stt.AudioFormats.WAV, codec=stt.AudioCodecs.PCM, bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000, channel=stt.AudioChannels.CHANNEL_MONO)
    ear = stt.async_get_speech_to_text_entity(hass, "stt.friendly_assist")
    async def mic(broken=False):
        for c in (b"mets ", b"France ", b"Inter"):
            await asyncio.sleep(0); yield c
            if broken: raise TimeoutError("microphone")
    async def listen(a="ok", b="ok", **kw):
        one.mode, two.mode, one.heard, two.heard = a, b, None, None
        r = await ear.internal_async_process_audio_stream(meta, mic(**kw))
        assert r.result == stt.SpeechResultState.SUCCESS
        print("speech", a, b, "->", r.text); return r.text
    assert await listen() == fa.NOT_UNDERSTOOD  # no engine exists
    await hass.data[STT_COMPONENT].async_add_entities([one, two])
    assert ear.check_metadata(meta)
    assert await listen() == "un:mets France Inter" and two.heard is None
    for failure in ("503", "empty", "bug"):  # the backup always gets the whole recording
        assert await listen(failure) == "deux:mets France Inter"
    t = hass.loop.time(); assert await listen("slow") == "deux:mets France Inter"; assert hass.loop.time() - t < 0.5
    assert await listen("slow", "503") == "un:mets France Inter"  # the slow one still counts
    assert await listen("bad") == "deux:mets France Inter"
    assert await listen("503", "503") == fa.NOT_UNDERSTOOD
    try: await listen(broken=True); raise AssertionError("should fail")
    except TimeoutError: assert two.heard is None  # as without the add-on
class Mouth(tts.TextToSpeechEntity):
    """Fake voice: the audio is the text it was given."""
    _attr_name = "Pierre"; entity_id = "tts.pierre"; _attr_default_language = "fr_FR"
    _attr_supported_languages = ["fr_FR"]; _attr_supported_options = ["voice"]
    async def async_get_tts_audio(self, message, language, options):
        assert options == {"voice": "v"}; return "wav", message.encode()
    async def async_stream_tts_audio(self, request):
        assert request.options == {"voice": "v"}
        async def audio():
            async for text in request.message_gen: yield text.encode()
        return tts.TTSAudioResponse("wav", audio())
async def check_voice(hass):
    voice = hass.data[TTS_COMPONENT].get_entity("tts.friendly_assist")
    assert voice.supported_languages == ["fr_FR"] and voice.supported_options == ["voice"]  # not loaded yet
    try: await voice.async_get_tts_audio("a", "fr_FR", {}); raise AssertionError("should fail")
    except HomeAssistantError: pass
    await hass.data[TTS_COMPONENT].async_add_entities([Mouth()])
    assert voice.default_language == "fr_FR" and voice.async_supports_streaming_input()
    said = await voice.async_internal_get_tts_audio("Il est 16:48", "fr_FR", {"voice": "v"})
    print("voice", said); assert said == ("wav", "Il est 16 heures 48".encode())
    async def pieces():
        for p in ("Il est 1", "6 ", "h 4", "8. Il fait 20 ", "°C."): yield p
    answer = await voice.internal_async_stream_tts_audio(tts.TTSAudioRequest("fr_FR", {"voice": "v"}, pieces()))
    said = [d.decode() async for d in answer.data_gen]
    print("voice", said); assert said == ["Il est 16 heures 48. ", "Il fait 20 degrés."]
async def check_acknowledge(hass):
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from friendly_assist.acknowledge import Acknowledger
    entry = config_entries.ConfigEntry(data={}, discovery_keys={}, domain="t", minor_version=1, options={}, source="user", subentries_data=None, title="t", unique_id=None, version=1)
    hass.config_entries._entries[entry.entry_id] = entry
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("t", "1")})
    for domain in ("assist_satellite", "media_player"):
        er.async_get(hass).async_get_or_create(domain, "t", "1", suggested_object_id="voix", device_id=device.id)
    spoken = []
    async def speak(call): spoken.append(call.data)
    hass.services.async_register("tts", "speak", speak)
    ack = Acknowledger({"after": 0.1, "message": "Un instant.", "tts_engine": "tts.x", "language": "fr_FR", "voice": "v"})
    for before, after, count in (("listening", "processing", 1), ("listening", "responding", 0), ("idle", "idle", 0)):
        spoken.clear(); hass.states.async_set("assist_satellite.voix", before); ack.speech_ended(hass)
        hass.states.async_set("assist_satellite.voix", after); await asyncio.sleep(0.25)
        print("acknowledge", before, after, len(spoken)); assert len(spoken) == count
        assert all(d["media_player_entity_id"] == "media_player.voix" for d in spoken)
    # An answer that begins: « un instant » is dropped, even at the last moment (being sent) and while
    # the device still says « processing »
    async def slow_speak(call): await asyncio.sleep(0.1); spoken.append(call.data)
    hass.services.async_register("tts", "speak", slow_speak)
    for when in (0.05, 0.15):
        spoken.clear(); hass.states.async_set("assist_satellite.voix", "listening"); ack.speech_ended(hass)
        hass.states.async_set("assist_satellite.voix", "processing"); await asyncio.sleep(when)
        ack.answer_begins(); await asyncio.sleep(0.3); assert not spoken, when
        hass.states.async_set("assist_satellite.voix", "listening"); ack.speech_ended(hass)
        hass.states.async_set("assist_satellite.voix", "processing"); await asyncio.sleep(when)
        hass.states.async_set("assist_satellite.voix", "responding"); await asyncio.sleep(0.3); assert not spoken, when
    # The agent says so at its first word (not at a tool, nor at its last word)
    agent = hass.data[DATA_COMPONENT].get_entity("conversation.friendly_assist")
    began, clock = [], hass.loop.time
    class Spy:
        def answer_begins(self): began.append(clock())
    agent._acknowledger = Spy()
    for text, first in (("lent parle", 0), ("lent outil", 1.2)):  # 0.6 s of silence, then a 0.6 s tool
        began.clear(); start = clock()
        await conversation.async_converse(hass, text, None, core.Context(), "fr", "conversation.friendly_assist")
        print("first word", text, round(began[0] - start, 2)); assert abs(began[0] - start - first) < 0.2 and clock() - start > 0.5
async def main():
    from homeassistant import bootstrap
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
            if ui.text.startswith("lent"): return await self.slow(ui, log)
            if ui.text.startswith("mets"):
                await self.play(ui, log)
            if ui.text.startswith("action"):
                call = llm.ToolInput(tool_name="lms_play", tool_args={}, id="t1")
                log.content.append(conversation.AssistantContent(agent_id=self.entity_id, tool_calls=[call]))
                if ui.text != "action sans reponse":
                    data = {"success": True, "result": {"resultat": {"ok": True, "say": "Je mets FIP."}}}
                    log.content.append(conversation.ToolResultContent(agent_id=self.entity_id, tool_call_id="t1", tool_name="lms_play", result=llm.ToolResult(data=data)))
                raise HomeAssistantError("503 after the action")
            log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=self.entity_id, content=f"vu {len(log.content)} : {ui.text} ?"))
            return conversation.async_get_result_from_chat_log(ui, log)
        finished = 0
        async def slow(self, ui, log):
            """Through Home Assistant's own stream, as Gemini does. "outil" / "parle": something before the long wait."""
            class Api:
                async def async_call_tool(self, call):
                    Fake.tools += 1; await asyncio.sleep(0.6)
                    return llm.ToolResult(data={"result": {"resultat": {"ok": True, "say": "Trouvé."}}})
            log.llm_api = Api()
            async def stream():
                if "outil" in ui.text:
                    yield {"role": "assistant", "tool_calls": [llm.ToolInput(tool_name="script__lms_find", tool_args={}, id="s1")]}
                if "parle" in ui.text: yield {"role": "assistant", "content": "Je "}
                await asyncio.sleep(0.6)
                yield {"role": "assistant", "content": "fini"} if "parle" not in ui.text else {"content": "fini"}
            async for _ in log.async_add_delta_content_stream(self.entity_id, stream()): pass
            type(self).finished += 1
            return conversation.async_get_result_from_chat_log(ui, log)
        tools = 0
        async def play(self, ui, log):
            """Calls the tools, then takes 1 s to write its own answer, as Gemini does."""
            sayings = [("script__lms_play", True, "Je mets FIP.")]
            if "volume" in ui.text: sayings.append(("script__lms_control", True, "Le son est à 30."))
            if "inconnu" in ui.text: sayings = [("script__lms_play", False, "Introuvable.")]
            if "cherche" in ui.text: sayings = [("script__lms_find", True, "Trouvé.")]
            calls = [llm.ToolInput(tool_name=n, tool_args={}, id=f"c{i}") for i, (n, _, _) in enumerate(sayings)]
            log.content.append(conversation.AssistantContent(agent_id=self.entity_id, tool_calls=calls))
            for i, (n, ok, say) in enumerate(sayings):
                await asyncio.sleep(0.1)
                log.content.append(conversation.ToolResultContent(agent_id=self.entity_id, tool_call_id=f"c{i}", tool_name=n, result=llm.ToolResult(data={"result": {"resultat": {"ok": ok, "say": say}}})))
            await asyncio.sleep(1); type(self).finished += 1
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
    hass.data[STT_COMPONENT] = entity_component.EntityComponent(logging.getLogger("s"), "stt", hass)
    hass.data[TTS_COMPONENT] = entity_component.EntityComponent(logging.getLogger("t"), "tts", hass)
    conf = fa.CONFIG_SCHEMA({"friendly_assist": {"name": "T", "agents": ["conversation.fake", "conversation.backup"], "agent_patience": 0.3, "error_message": MSG, "not_understood_message": UNCLEAR, "speech_patience": 0.2, "voice_engine": "tts.pierre", "speech_engines": ["stt.un", "stt.absent", "stt.deux"]}})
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
    async def timed(text):
        t = hass.loop.time(); return await say(text), hass.loop.time() - t
    # The tool's sentence at once, without waiting for the AI to repeat it
    said, sec = await timed("mets fip"); assert said == "Je mets FIP." and sec < 0.6 and Fake.finished == 0
    said, sec = await timed("mets fip volume 30"); assert said == "Je mets FIP. Le son est à 30." and sec < 0.8 and Fake.finished == 0
    for text in ("mets fip et baisse", "mets inconnu", "mets cherche"):  # the AI must finish these
        said, sec = await timed(text); assert text in said and sec > 1
    assert Fake.finished == 3 and "apres" in await say("apres")
    # Nobody else to ask: a slow agent is waited for
    Fake.finished = 0; assert await say("lent") == "fini" and Fake.finished == 1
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
    # Slow agent: dropped if it did nothing, kept once it has spoken or started a tool
    Fake.finished = Fake.tools = 0
    said, sec = await timed("lent"); assert said == "secours : lent" and sec < 0.55
    await asyncio.sleep(0.6); assert Fake.finished == 0  # really stopped
    Backup.asked.clear()
    assert await say("lent parle") == "Je fini"
    assert await say("lent outil") == "fini" and Fake.tools == 1
    assert await say("mets cherche encore") and Backup.asked == [] and Fake.finished == 3
    heard = []  # the voice still hears everything, once, and only from the agent that answers
    with chat_session.async_get_chat_session(hass, None, context=cx) as ses:
        for text, expected in (("lent parle", "Je fini"), ("lent", "secours : lent")):
            heard.clear()
            ui = conversation.ConversationInput(text=text, context=cx, conversation_id=ses.conversation_id, device_id=None, satellite_id=None, language="fr", agent_id="conversation.friendly_assist")
            with conversation.async_get_chat_log(hass, ses, ui, chat_log_delta_listener=lambda log, d: heard.append(d.get("content") or "")) as log:
                listener = log.delta_listener; keep, cid = cid, ses.conversation_id
                assert await say(text) == expected and log.delta_listener is listener; cid = keep
            print("voice heard", heard); assert "".join(heard) == ("Je fini" if "parle" in text else "")
    await check_acknowledge(hass)
    hass.states.async_remove("conversation.fake"); await hass.data[DATA_COMPONENT].async_remove_entity("conversation.fake")
    assert await say("absent") == "secours : absent"
    assert await say("les deux bis") == MSG
    assert await say(fa.NOT_UNDERSTOOD) == UNCLEAR
    await check_speech(hass)
    await check_voice(hass)
    print("direct features", hass.states.get("conversation.friendly_assist").attributes)
    print("ALL OK")
    await hass.async_stop(force=True)
asyncio.run(main())
