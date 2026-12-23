"""Conversational boundaries and masked transport failures."""

import json

import pytest

from proofpilot.domain import cloud_speech as speech


def test_stream_partial_and_final_are_separate():
    item = {
        "item_id": "turn_1",
        "type": "conversation.item.input_audio_transcription.text",
        "text": "我不",
        "stash": "会重试",
    }
    assert speech.realtime_event(json.dumps(item)) == {"type": "partial", "text": "我不会重试", "id": "turn_1"}
    item.update(type="conversation.item.input_audio_transcription.completed", transcript="我不会直接重试。")
    assert speech.realtime_event(json.dumps(item)) == {"type": "final", "text": "我不会直接重试。", "id": "turn_1"}
    assert speech.realtime_event(json.dumps({"type": "input_audio_buffer.speech_started", "item_id": "turn_2"})) == {
        "type": "start",
        "id": "turn_2",
    }
    with pytest.raises(speech.SpeechFailure):
        speech.realtime_event(
            json.dumps({"type": "conversation.item.input_audio_transcription.failed", "error": "private"})
        )


async def test_connection_timeout_reopens_once_only_before_any_audio(monkeypatch):
    attempts = []

    class Remote:
        async def close(self):
            pass

    async def network(*a, **kw):
        attempts.append(a[0])
        if len(attempts) == 1:
            raise TimeoutError()
        return Remote()

    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture")
    monkeypatch.setattr(speech, "connect", network)
    async with speech.open_socket("wss://127.0.0.1:9/") as ws:
        assert isinstance(ws, Remote)
    assert len(attempts) == 2
    attempts.clear()
    with pytest.raises(TimeoutError):
        async with speech.open_socket("wss://127.0.0.1:9/"):
            raise TimeoutError()
    assert len(attempts) == 2


async def test_warm_socket_handed_off_once_and_idle_close(monkeypatch):
    import asyncio

    opened = []

    class Fake:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    async def connect(endpoint):
        opened.append(Fake())
        return opened[-1]

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    slot.prepare()
    await asyncio.sleep(0)
    assert len(opened) == 1
    async with slot.use() as (ws, reused):
        assert reused and ws is opened[0] and not ws.closed
    assert opened[0].closed and slot.pending is None
    slot.prepare()
    await asyncio.sleep(0)
    slot.close()
    await asyncio.sleep(0)
    assert opened[-1].closed
    slot.prepare()
    assert slot.pending is None


async def test_new_sentence_replaces_an_expiring_idle_connection_once(monkeypatch):
    """长停顿后说完最后一句时，旧的空闲连接不应在生成问题期间到期。"""
    import asyncio

    opened = []

    class Socket:
        closed = False

        async def close(self):
            self.closed = True

    async def connect(_endpoint):
        opened.append(Socket())
        return opened[-1]

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await asyncio.sleep(0)
    slot.expires.cancel()
    slot.expires = asyncio.get_running_loop().call_later(0.5, slot.discard)
    slot.prepare()
    slot.prepare()
    await asyncio.sleep(0)
    async with slot.use() as (selected, reused):
        assert len(opened) == 2
        assert opened[0].closed and selected is opened[1]
    assert opened[1].closed


async def test_late_handshake_uses_the_wait_already_spent_during_question_generation(monkeypatch):
    """预连接已耗尽等待窗口时立即取消，并且只有新连接可用于合成。"""
    import asyncio

    entered = asyncio.Event()
    stopped = asyncio.Event()
    attempts = []

    class Socket:
        async def close(self):
            pass

    async def connect(_endpoint):
        attempts.append(Socket())
        if len(attempts) == 1:
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        return attempts[-1]

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await entered.wait()
    slot.opened_at -= 2
    async with asyncio.timeout(0.5):
        async with slot.use() as (active, reused):
            assert stopped.is_set() and len(attempts) == 2
            assert active is attempts[1] and not reused
    assert slot.pending is None


async def test_idle_discard_keeps_its_background_close_until_the_connection_is_closed(monkeypatch):
    """事件循环对后台任务只持弱引用。空闲连接的关闭要被持有到结束，服务退出时也能等它。"""
    import asyncio

    class Socket:
        def __init__(self):
            self.gate = asyncio.Event()
            self.closed = False

        async def close(self):
            await self.gate.wait()
            self.closed = True

    async def connect(_endpoint):
        return Socket()

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await asyncio.sleep(0)
    idle = slot.pending.result()
    slot.discard()
    await asyncio.sleep(0)
    assert not idle.closed and speech._closing
    idle.gate.set()
    await speech.release()
    assert idle.closed and not speech._closing


async def test_a_handshake_that_finishes_as_it_is_abandoned_is_closed(monkeypatch):
    """等待预连接超时后会停下这次握手。连接若恰好已经建成，不能丢在不关闭的状态，也不能拿来合成。"""
    import asyncio

    entered = asyncio.Event()
    made = []

    class Socket:
        closed = False

        async def close(self):
            self.closed = True

    async def connect(_endpoint):
        if not made:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass
        made.append(Socket())
        return made[-1]

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await entered.wait()
    slot.opened_at -= 2
    async with asyncio.timeout(0.5):
        async with slot.use() as (active, reused):
            await asyncio.sleep(0)
            assert len(made) == 2 and not reused and active is made[1]
            assert made[0].closed
    assert made[1].closed and slot.pending is None


async def test_new_connection_does_not_wait_for_slow_handshake_cancellation(monkeypatch):
    """旧握手取消后的清理可能很慢。新通道应能先投入使用，迟到的连接也要回收。"""
    import asyncio

    started, replacement = asyncio.Event(), asyncio.Event()
    closed = []

    class Socket:
        async def close(self):
            closed.append(self)

    old, new = Socket(), Socket()

    async def connect(_endpoint):
        if started.is_set():
            replacement.set()
            return new
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await replacement.wait()
            return old

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await started.wait()
    slot.opened_at -= 2
    try:
        async with asyncio.timeout(0.5):
            async with slot.use() as (active, reused):
                assert active is new and not reused
    finally:
        replacement.set()
        await speech.release()
    assert len(closed) == 2 and set(closed) == {old, new}


@pytest.mark.parametrize("operation", ["discard", "interrupt"])
async def test_abandoning_a_pending_handshake_reclaims_even_a_late_socket(monkeypatch, operation):
    """取消可能与握手成功重合。放弃的通道不能再被借用，也不能失去关闭责任。"""
    import asyncio

    entered, finish = asyncio.Event(), asyncio.Event()
    closed = []

    class Socket:
        async def close(self):
            closed.append(self)

    socket = Socket()

    async def connect(_endpoint):
        entered.set()
        try:
            await finish.wait()
        except asyncio.CancelledError:
            pass  # 模拟取消到达时，底层握手已经拿到了连接。
        return socket

    async def play():
        async with slot.use():
            pytest.fail("不应向已取消的播报移交连接")

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await entered.wait()
    if operation == "discard":
        slot.close()
    else:
        playing = asyncio.create_task(play())
        await asyncio.sleep(0)
        assert slot.pending is None
        playing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await playing
    finish.set()
    await speech.release()
    assert closed == [socket]


async def test_exceptional_lifespan_exit_still_drains_voice_and_closes_database(monkeypatch):
    """应用异常退出时也要按顺序释放服务。"""
    from proofpilot.api import main as api

    calls = []

    async def record(step):
        calls.append(step)

    monkeypatch.setattr(api.db_manager, "initialize", lambda: None)
    monkeypatch.setattr(api.db_manager, "create_tables", lambda: record("start"))
    monkeypatch.setattr(api.db_manager, "close", lambda: record("close"))
    monkeypatch.setattr(speech, "release", lambda: record("drain"))
    with pytest.raises(RuntimeError, match="shutdown"):
        async with api.lifespan(api.app):
            raise RuntimeError("shutdown")
    assert calls == ["start", "drain", "close"]


async def test_shutdown_waits_for_background_speech_closes(monkeypatch):
    """服务退出时等后台的连接关闭结束，再关数据库。"""
    import asyncio

    from proofpilot.api import main as api

    calls = []

    async def database(step):
        calls.append(step)

    monkeypatch.setattr(api.db_manager, "initialize", lambda: None)
    monkeypatch.setattr(api.db_manager, "create_tables", lambda: database("create"))
    monkeypatch.setattr(api.db_manager, "close", lambda: database("close"))
    gate, started, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Socket:
        async def close(self):
            started.set()
            await gate.wait()
            stopped.set()

    async def connect(_endpoint):
        return Socket()

    monkeypatch.setattr(speech, "_connect", connect)

    async def scenario():
        slot = speech.PreparedVoice()
        slot.prepare()
        await slot.pending
        slot.close()
        await started.wait()
        async with api.lifespan(api.app):
            pass
        return stopped.is_set()

    run = asyncio.create_task(scenario())
    await started.wait()
    await asyncio.sleep(0)
    assert not run.done() and calls == ["create"]
    gate.set()
    assert await asyncio.wait_for(run, 1) and calls == ["create", "close"]


def test_first_packet_keeps_the_attack_and_a_full_playout_window():
    """只去除首包中的编码底噪，保留开口前12ms、首字与至少320ms可播放数据。"""
    from array import array

    lead = array("h", [1, -2] * 552)
    speech_data = array("h", [18, -22, 100, -175] * 2100)
    packet = (lead + speech_data).tobytes()
    cut = speech.initial_padding(packet)
    assert cut == (len(lead) - 288) * 2
    assert packet[cut + 576 :] == speech_data.tobytes()
    assert len(packet[cut:]) >= 15360
    assert speech.initial_padding(packet[:15360]) == 0
    assert speech.initial_padding(speech_data.tobytes()) == 0
    assert speech.initial_padding(bytes(24000)) == 0
    assert speech.initial_padding(bytes(12000) + speech_data.tobytes()) == 0
    assert speech.initial_padding(bytes(6000) + speech_data.tobytes()) == 96 * 24 * 2
    assert speech.initial_padding(bytes(6000) + speech_data.tobytes()[:12432]) == 64 * 24 * 2


def test_streaming_segments_keep_order_and_ignore_heartbeats():
    def msg(**item):
        return json.dumps({"header": {"event": "result-generated"}, "payload": {"output": {"sentence": item}}})

    initial = speech.transcript(msg(sentence_id=0, text="我不", begin_time=0))
    last = speech.transcript(msg(sentence_id=0, text="我不会。", sentence_end=True, begin_time=0, end_time=900))
    assert initial["type"] == "partial" and initial["id"] == "s0" and initial["end"] is None
    assert last["type"] == "final" and last["id"] == initial["id"] and last["end"] == 900
    assert speech.transcript(msg(sentence_id=1, heartbeat=True, text="静音")) is None
    assert speech.transcript(msg(sentence_id=1, text="", sentence_end=True))["text"] == ""
    assert speech.transcript(msg(text="继续", begin_time=450))["id"] == "t450"


async def test_streaming_is_default_and_uses_only_static_vocabulary(monkeypatch):
    from contextlib import asynccontextmanager

    requests = []

    @asynccontextmanager
    async def capture(*args, **kwargs):
        requests.append((args, kwargs))
        yield None, "fake"

    monkeypatch.setattr(speech, "stream", capture)
    monkeypatch.delenv("STUDIO_ASR_MODEL", raising=False)
    async with speech.listen_stream("秘密简历字段") as recognizer:
        assert recognizer.task == "fake"
    args, kw = requests.pop()
    assert kw["model"] == "qwen-audio-3.1-asr-flash-streaming"
    assert "秘密简历字段" not in str((args, kw))
    assert args[1]["heartbeat"] and "Redis" in args[1]["vocabulary"]
    vocabulary = args[1]["vocabulary"]
    assert not set(speech.DATA_TERMS).intersection(vocabulary)
    assert set(vocabulary.values()) <= {1, 2, 3, 4, 5, 50}
    async with speech.listen_stream("秘密简历字段", selected=("主库", "不允许的原话")):
        pass
    args, kw = requests.pop()
    assert args[1]["vocabulary"]["主库"] == 50
    assert not {"消费端", "从库"}.intersection(args[1]["vocabulary"])
    assert "秘密简历字段" not in str((args, kw)) and "不允许的原话" not in str((args, kw))
    monkeypatch.setenv("STUDIO_ASR_MODEL", "unsupported")
    with pytest.raises(speech.SpeechFailure):
        async with speech.listen_stream(""):
            pass
    assert not requests


@pytest.mark.parametrize("stage", ["code", "vibe", "project"])
def test_selected_source_or_coding_stages_enable_data_terms(stage):
    """只在已选的源码和实战安排里整体启用数据库用语。"""
    plan = {"stages": [{"id": stage}], "material": {"scan_id": "source"}}
    terms = speech.session_terms(plan)
    assert terms == ("消费端", "主库", "从库")
    assert all(speech.streaming_parameters(terms)["vocabulary"][word] == 50 for word in terms)


async def test_selected_terms_match_the_authorized_session_and_only_explicit_evidence():
    """跨场次、其他投递、岗位名称和链接均不能为当前听写添加词。"""
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from proofpilot.api.routers.live_audio import selected_terms
    from proofpilot.domain.models import Record

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Record.__table__.create)
        async with AsyncSession(engine) as db:
            profile = {"role": "主库开发", "company": "从库", "links": ["消费端"], "exclusions": "主库"}
            hr = {"stages": [{"id": "match"}], "material": {"scan_id": "unused", "dossier": profile}}
            for mission, sid, plan in [
                ("other", "hr", {"stages": [{"id": "code"}]}),
                ("mine", "tech", {"stages": [{"id": "vibe"}]}),
                ("mine", "hr", hr),
                ("mine", "explicit", {"material": {"dossier": {"jd": "从库同步", "projects": [{"stack": "消费端"}]}}}),
            ]:
                db.add(Record(mission_id=mission, kind="interview_plan", data={"session_id": sid, **plan}))
            await db.commit()
            assert await selected_terms(db, "mine", "hr") == ()
            assert await selected_terms(db, "mine", "missing") == ()
            assert await selected_terms(db, "mine", "tech") == speech.DATA_TERMS
            assert await selected_terms(db, "mine", "explicit") == ("消费端", "从库")
            assert speech.session_terms({"material": {"claim": "核对主库记录"}}) == ("主库",)
            assert speech.session_terms({"stages": [{"id": "project"}]}) == ()
    finally:
        await engine.dispose()


async def test_each_interviewer_has_one_known_voice_and_short_spoken_prompt(monkeypatch):
    from contextlib import asynccontextmanager

    requests = []

    class Fake:
        async def send(self, message):
            pass

        async def recv(self):
            return json.dumps({"header": {"event": "task-finished"}})

    @asynccontextmanager
    async def capture(*args, **kwargs):
        requests.append((args, kwargs))
        yield Fake(), "fake"

    monkeypatch.setattr(speech, "stream", capture)
    monkeypatch.delenv("STUDIO_TTS_MODEL", raising=False)
    for role in ["技术一面", "技术二面", "综合面"]:
        assert [item async for item in speech.synthesize("这个怎么验证？", role)] == []
    assert len({args[1]["voice"] for args, kw in requests}) == 3
    for args, kw in requests:
        assert args[1].get("instruction") and args[1]["sample_rate"] == 24000
        assert kw["model"] == "qwen-audio-3.1-tts-flash"
    monkeypatch.setenv("STUDIO_TTS_MODEL", "cosyvoice-v3-flash")
    requests.clear()
    assert [item async for item in speech.synthesize("那结果呢？", "技术二面")] == []
    assert "instruction" not in requests[0][0][1]
    assert requests[0][0][1]["voice"] == "longsanshu_v3"
    monkeypatch.setenv("STUDIO_TTS_MODEL", "other")
    with pytest.raises(speech.SpeechFailure):
        await anext(speech.synthesize("什么？", "综合面"))


async def test_continuous_playback_has_no_partial_or_truncated_question(monkeypatch):
    from contextlib import asynccontextmanager

    closed = []
    packets = iter([b"first", b"last", json.dumps({"header": {"event": "task-finished"}})])

    class Fake:
        async def send(self, data):
            pass

        async def recv(self):
            return next(packets)

    @asynccontextmanager
    async def capture(kind, params, **kwargs):
        assert kind == "tts" and params["format"] == "mp3" and params["bit_rate"] == 64
        try:
            yield Fake(), "fixture"
        finally:
            closed.append(True)

    monkeypatch.setattr(speech, "stream", capture)
    audio = speech.synthesize("同一个请求呢？", "技术一面", continuous=True)
    assert await anext(audio) == b"firstlast"
    assert not closed
    await audio.aclose()
    assert closed
    packets = iter([b"not-complete", json.dumps({"header": {"event": "task-failed"}})])
    with pytest.raises(speech.SpeechFailure):
        await anext(speech.synthesize("少了后半句", "技术一面", continuous=True))
    assert len(closed) == 2


async def test_http_player_releases_provider_after_sending_clip(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from proofpilot.api.routers import live_audio as router

    sent = []

    @asynccontextmanager
    async def ctx():
        yield object()

    async def active(*args):
        pass

    async def synth(*args, **kwargs):
        try:
            yield b"audio"
        finally:
            sent.append("closed")

    async def send(event):
        if event["type"] == "http.response.body":
            sent.append(event["body"])

    monkeypatch.setattr(router, "require_active", active)
    monkeypatch.setattr(router.db_manager, "get_async_session_context", ctx)
    monkeypatch.setattr(router.speech, "synthesize", synth)
    response = await router.say(
        "m", "s", router.Say(role="综合面", text="说说这个决定？", continuous=True), SimpleNamespace(id=1)
    )
    await response({"type": "http"}, None, send)
    assert sent == [b"audio", "closed"]

    async def disconnect(_event):
        raise OSError()

    failed = await router.say(
        "m", "s", router.Say(role="综合面", text="说说这个决定？", continuous=True), SimpleNamespace(id=1)
    )
    with pytest.raises(OSError):
        await failed({"type": "http"}, None, disconnect)
    assert sent == [b"audio", "closed", "closed"]


@pytest.mark.parametrize("case", ["quick", "limit", "rejected", "aborted"])
async def test_complete_clip_uses_one_stream_and_closes_it(monkeypatch, case):
    import asyncio

    opened, released = [], []
    never = asyncio.Event()

    async def simulate(text, role, **kw):
        opened.append((text, role, kw.get("prepared")))
        try:
            if case == "rejected":
                raise speech.SpeechFailure("AccessDenied")
            if case in {"limit", "aborted"}:
                await never.wait()
            yield b"clip"
        finally:
            released.append(True)

    monkeypatch.setattr(speech, "synthesize", simulate)
    slot = object()
    clip = speech.complete_clip("测试问题", "综合面", prepared=slot, deadline=0.12)
    try:
        if case in {"limit", "rejected"}:
            with pytest.raises((speech.SpeechFailure, TimeoutError)):
                await anext(clip)
        elif case == "aborted":
            op = asyncio.create_task(anext(clip))
            await asyncio.sleep(0.04)
            op.cancel()
            with pytest.raises(asyncio.CancelledError):
                await op
        else:
            assert await anext(clip) == b"clip"
    finally:
        await clip.aclose()
    assert opened == [("测试问题", "综合面", slot)]
    assert released == [True]


async def test_preview_has_a_fixed_prompt_is_reused_and_safely_closes(monkeypatch):
    import asyncio

    from proofpilot.api.routers import live_audio as router

    seen = []

    async def once(text, role, **kwargs):
        seen.append((text, role))
        await asyncio.sleep(0.02)
        try:
            yield b"example"
        finally:
            seen.append("closed")

    monkeypatch.setattr(router.speech, "complete_clip", once)
    monkeypatch.setattr(router, "_previews", {})
    monkeypatch.setattr(router, "_preview_locks", {})
    results = await asyncio.gather(*(router.preview("技术二面", object()) for _ in range(3)))
    assert all(r.media_type == "audio/mpeg" and r.body == b"example" for r in results)
    assert seen == [(router.SAMPLES["技术二面"], "技术二面"), "closed"]


async def test_before_judge_warmup_neither_submits_nor_finishes_transcription():
    from proofpilot.api.routers.live_audio import pump_input

    events = iter(
        [
            {"type": "websocket.receive", "text": "prepare_voice"},
            {"type": "websocket.receive", "bytes": b"\0\1"},
            {"type": "websocket.disconnect"},
        ]
    )
    observed = []

    class Client:
        async def receive(self):
            return next(events)

    class Input:
        async def push(self, frame):
            observed.append(frame)

        async def finish(self):
            observed.append("end")

    class Slot:
        def prepare(self):
            observed.append("ready")

    await pump_input(Client(), Input(), Slot())
    assert observed == ["ready", b"\0\1"]


async def test_buffered_playback_preserves_one_stream(monkeypatch):
    seen = []

    async def simulate(*args, **kwargs):
        seen.append(("open", kwargs.get("buffered")))
        try:
            yield b"begin"
            yield b"end"
        finally:
            seen.append(("close", True))

    monkeypatch.setattr(speech, "synthesize", simulate)
    stream = speech.complete_clip("测试", "技术一面", buffered=True, deadline=0.13)
    assert [part async for part in stream] == [b"begin", b"end"]
    assert seen == [("open", True), ("close", True)]


async def test_interview_starts_on_a_playable_window_and_preserves_the_tail(monkeypatch):
    """不必等到整句结束，字节少于首个可播窗口时也不逐帧发包。"""
    from contextlib import asynccontextmanager

    head = b"\x01\x00" * 2400
    rest = b"\x02\x00" * 6000
    tail = b"\x03\x00" * 500
    packets = iter([head, rest, tail, json.dumps({"header": {"event": "task-finished"}})])
    received = []

    class Fake:
        async def send(self, data):
            pass

        async def recv(self):
            received.append(True)
            return next(packets)

        def feed(self, data, *, end=False):
            return data

    @asynccontextmanager
    async def capture(*args, **kwargs):
        yield Fake(), "fixture"

    monkeypatch.setattr(speech, "stream", capture)
    monkeypatch.setattr(speech, "SpeechDecoder", Fake)
    audio = speech.complete_clip("你会怎样核对订单？", "技术一面", buffered=True)
    assert await anext(audio) == head + rest
    assert len(received) == 2
    assert [chunk async for chunk in audio] == [tail]


async def test_empty_recognition_does_not_consume_a_voice_warmup():
    """静音终稿仍转发给页面闭合片段，但不为静音建立播报连接。"""
    from proofpilot.api.routers.live_audio import pump_output

    observed = []

    class Call:
        async def events(self):
            yield {"type": "final", "text": ""}
            yield {"type": "partial", "text": "我"}
            yield {"type": "final", "text": "我去核对订单。"}

        async def send_json(self, result):
            observed.append(result["text"])

        def prepare(self):
            observed.append("warm")

    call = Call()
    await pump_output(call, call, call)
    assert observed == ["", "我", "warm", "我去核对订单。"]


def test_voice_decoder_handles_split_mp3_header_and_flushes_last_frame():
    import io

    import av

    # 生成纯合成测试信号，不读取本机声卡或示例文件。
    sink = io.BytesIO()
    with av.open(sink, mode="w", format="mp3", options={"write_xing": "0"}) as container:
        track = container.add_stream("mp3", rate=24000)
        track.layout = "mono"
        track.bit_rate = 64000
        for _ in range(30):
            frame = av.AudioFrame(format="s16", layout="mono", samples=2400)
            frame.sample_rate = 24000
            frame.planes[0].update(bytes(frame.planes[0].buffer_size))
            for packet in track.encode(frame):
                container.mux(packet)
        for packet in track.encode():
            container.mux(packet)
    raw = sink.getvalue()
    assert raw.startswith(b"ID3")
    reader = speech.SpeechDecoder()
    output = b"".join(reader.feed(raw[i : i + 317]) for i in range(0, len(raw), 317))
    output += reader.feed(b"", end=True)
    with av.open(io.BytesIO(raw)) as container:
        expected = sum(frame.samples for frame in container.decode(audio=0))
    assert len(output) == expected * 2 and expected >= 3 * 24000
    reader = speech.SpeechDecoder()
    assert reader.feed(raw[:2]) == b""
    assert reader.feed(raw[2:9]) == b""
    assert reader.feed(raw[9:]) + reader.feed(b"", end=True) == output
    with pytest.raises(speech.SpeechFailure):
        speech.SpeechDecoder().feed(b"ID3", end=True)


@pytest.mark.parametrize("case", ["before_text", "rejected", "after_text", "cancelled"])
async def test_a_stalled_prepared_tts_only_changes_transport_before_sending_text(monkeypatch, case):
    """未确认启动的预连接可以放弃。拒绝、取消、已经发过文字时不能再次发送。"""
    import asyncio
    from contextlib import asynccontextmanager

    records = []
    closed = []

    class Remote:
        def __init__(self):
            self.sent = []
            records.append(self.sent)

        async def send(self, packet):
            self.sent.append(json.loads(packet))

        async def recv(self):
            if len(self.sent) == 1:
                if len(records) == 1 and case == "before_text":
                    await asyncio.sleep(3)
                if case == "cancelled":
                    raise asyncio.CancelledError
                if case == "rejected":
                    return json.dumps({"header": {"event": "task-failed", "error_code": "AccessDenied"}})
                return json.dumps({"header": {"event": "task-started"}})
            if case == "after_text":
                raise TimeoutError
            if not getattr(self, "delivered", False):
                self.delivered = True
                return b"synthetic audio"
            return json.dumps({"header": {"event": "task-finished"}})

    @asynccontextmanager
    async def opener(endpoint=None):
        remote = Remote()
        try:
            yield remote
        finally:
            closed.append(remote.sent)

    class Slot:
        @asynccontextmanager
        async def use(self):
            async with opener() as remote:
                yield remote, True

    monkeypatch.setattr(speech, "configured", lambda: True)
    monkeypatch.setattr(speech, "open_socket", opener)

    async def consume():
        async for _ in speech.complete_clip("这个条件呢？", "技术一面", prepared=Slot(), deadline=1.6):
            pass

    if case == "before_text":
        await consume()
    else:
        expected = {"cancelled": asyncio.CancelledError, "rejected": speech.SpeechFailure, "after_text": TimeoutError}
        with pytest.raises(expected[case]):
            await consume()
    assert len(records) == (2 if case == "before_text" else 1) and closed == records
    assert len({r[0]["header"]["task_id"] for r in records}) == len(records)
    text_count = sum(packet["header"]["action"] == "continue-task" for record in records for packet in record)
    assert text_count == (1 if case in {"before_text", "after_text"} else 0)


async def test_empty_preparation_slot_cannot_shorten_a_fresh_handshake(monkeypatch):
    import asyncio

    attempts = []

    class Fresh:
        close_code = None

        async def send(self, packet):
            assert json.loads(packet)["header"]["action"] == "run-task"

        async def recv(self):
            await asyncio.sleep(0.81 if len(attempts) == 1 else 3)
            return json.dumps({"header": {"event": "task-started"}})

        async def close(self):
            pass

    async def connect(endpoint):
        attempts.append(endpoint)
        return Fresh()

    monkeypatch.setattr(speech, "_connect", connect)
    monkeypatch.setattr(speech, "configured", lambda: True)
    async with asyncio.timeout(1.65):
        async with speech.stream("tts", {}, prepared=speech.PreparedVoice(), refresh_idle=True):
            assert len(attempts) == 1


async def test_idle_channel_close_cannot_delay_opening_the_replacement(monkeypatch):
    """旧连接的关闭回执可能慢于新连接。只有新连接能接收内容，结束时都必须释放。"""
    import asyncio
    from contextlib import asynccontextmanager

    started_close = asyncio.Event()
    delivered = asyncio.Event()
    released = []
    opens = []

    class Channel:
        def __init__(self, idle):
            self.idle = idle

        async def send(self, packet):
            action = json.loads(packet)["header"]["action"]
            if action == "continue-task":
                assert not self.idle
                delivered.set()

        async def recv(self):
            if self.idle:
                raise TimeoutError
            return json.dumps({"header": {"event": "task-started"}})

    class Slot:
        @asynccontextmanager
        async def use(self):
            try:
                yield Channel(True), True
            finally:
                started_close.set()
                await delivered.wait()
                released.append("old")

    @asynccontextmanager
    async def fresh(endpoint):
        opens.append(endpoint)
        try:
            yield Channel(False)
        finally:
            released.append("new")

    monkeypatch.setattr(speech, "configured", lambda: True)
    monkeypatch.setattr(speech, "open_socket", fresh)
    async with asyncio.timeout(1.2):
        async with speech.stream("tts", {}, prepared=Slot(), refresh_idle=True) as (remote, token):
            await started_close.wait()
            await remote.send(speech.packet(token, "continue-task", input={"text": "回场提问"}))
    assert len(opens) == 1 and sorted(released) == ["new", "old"]


@pytest.mark.parametrize("twice", [False, True])
async def test_cancelling_during_the_replacement_handshake_settles_the_retired_close(monkeypatch, twice):
    """换连接途中取消：移交出去的关闭任务必须收拢。再次取消时中断关闭并等它结束，不留后台任务。"""
    import asyncio
    from contextlib import asynccontextmanager

    released = []
    blocking = asyncio.Event()

    class Channel:
        close_code = None

        async def send(self, packet):
            pass

        async def recv(self):
            raise TimeoutError

    class Slot:
        @asynccontextmanager
        async def use(self):
            try:
                yield Channel(), True
            finally:
                released.append("old:closing")
                await blocking.wait()
                released.append("old:closed")

    @asynccontextmanager
    async def stalled(endpoint):
        await asyncio.sleep(3600)
        yield Channel()

    monkeypatch.setattr(speech, "configured", lambda: True)
    monkeypatch.setattr(speech, "open_socket", stalled)
    before = asyncio.all_tasks()
    opening = asyncio.ensure_future(speech.stream("tts", {}, prepared=Slot(), refresh_idle=True).__aenter__())
    await asyncio.sleep(0.01)
    opening.cancel()
    await asyncio.sleep(0.01)
    if twice:
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert released == ["old:closing"]
    else:
        # 与改动前一致：第一次取消仍等旧连接关完，关闭回执到来后才结束。
        assert not opening.done() and released == ["old:closing"]
        blocking.set()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert released == ["old:closing", "old:closed"]
    assert asyncio.all_tasks() - before == set()


async def test_failed_close_of_the_retired_connection_cannot_fail_the_replacement(monkeypatch):
    """旧连接关闭握手超时是被放弃资源的收尾，不应让已经换好的新连接失败。"""
    import asyncio
    from contextlib import asynccontextmanager

    closed = []

    class Channel:
        close_code = None

        def __init__(self, idle):
            self.idle = idle
            self.texts = 0

        async def send(self, packet):
            self.texts += json.loads(packet)["header"]["action"] == "continue-task"

        async def recv(self):
            if self.idle:
                raise TimeoutError
            return json.dumps({"header": {"event": "task-started"}})

    class Slot:
        @asynccontextmanager
        async def use(self):
            try:
                yield Channel(True), True
            finally:
                closed.append("old:closing")
                raise TimeoutError

    @asynccontextmanager
    async def fresh(endpoint):
        try:
            yield Channel(False)
        finally:
            closed.append("new")

    monkeypatch.setattr(speech, "configured", lambda: True)
    monkeypatch.setattr(speech, "open_socket", fresh)
    async with asyncio.timeout(1):
        async with speech.stream("tts", {}, prepared=Slot(), refresh_idle=True) as (remote, token):
            await remote.send(speech.packet(token, "continue-task", input={"text": "追问"}))
    assert sorted(closed) == ["new", "old:closing"] and remote.texts == 1


async def test_interrupting_a_clip_only_closes_its_own_connection_and_the_next_clip_still_plays(monkeypatch):
    """送出文本后被用户打断：只关闭当前连接，不另开连接，下一次播报照常可用。"""
    import asyncio

    opened = []

    class Socket:
        close_code = None

        def __init__(self):
            self.sent = []
            self.delivered = False
            opened.append(self)

        async def send(self, packet):
            self.sent.append(json.loads(packet)["header"]["action"])

        async def recv(self):
            if len(self.sent) == 1:
                return json.dumps({"header": {"event": "task-started"}})
            if not self.delivered:
                self.delivered = True
                return b"synthetic audio"
            return json.dumps({"header": {"event": "task-finished"}})

        async def close(self):
            self.close_code = 1000

    async def connect(endpoint):
        return Socket()

    monkeypatch.setattr(speech, "_connect", connect)
    monkeypatch.setattr(speech, "configured", lambda: True)
    slot = speech.PreparedVoice()
    slot.prepare()
    await asyncio.sleep(0)
    first = speech.synthesize("先问一个条件？", "技术一面", prepared=slot, refresh_idle=True)
    assert await anext(first) == b"synthetic audio"
    await first.aclose()
    assert len(opened) == 1 and opened[0].close_code == 1000
    slot.prepare()
    await asyncio.sleep(0)
    second = speech.synthesize("那这个条件呢？", "技术一面", prepared=slot, refresh_idle=True)
    assert [piece async for piece in second] == [b"synthetic audio"]
    assert len(opened) == 2 and [item.close_code for item in opened] == [1000, 1000]
    assert sum(item.sent.count("continue-task") for item in opened) == 2


...


async def test_legacy_rescue_setting_never_duplicates_slow_live_synthesis(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from proofpilot.api.routers import live_audio as router

    calls = []

    @asynccontextmanager
    async def db():
        yield object()

    async def active(*args):
        pass

    async def slow(text, role, **kwargs):
        calls.append(text)
        await asyncio.sleep(1.3)
        yield b"audio"

    monkeypatch.setenv("STUDIO_TTS_RESCUE", "1")
    monkeypatch.setattr(router.db_manager, "get_async_session_context", db)
    monkeypatch.setattr(router, "require_active", active)
    monkeypatch.setattr(router, "_channels", {(1, "m", "s", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"): object()})
    monkeypatch.setattr(speech, "synthesize", slow)
    response = await router.say(
        "m",
        "s",
        router.Say(role="综合面", text="测试问题", channel="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", buffered=True),
        SimpleNamespace(id=1),
    )
    await response.body_iterator.aclose()
    assert calls == ["测试问题"]


@pytest.mark.parametrize("failure", ["failed", "closed"])
async def test_asr_final_replaces_failed_prepared_handshake_before_say(monkeypatch, failure):
    """终稿到达时及时淘汰已失败或已关闭的预握手，避免播报时才串行建连。"""
    from proofpilot.api.routers.live_audio import pump_output

    class Socket:
        def __init__(self, closed=False):
            self.close_code = 1000 if closed else None
            self.closes = 0

        async def close(self):
            self.closes += 1

    sockets = []
    attempts = []

    async def connect(_endpoint):
        attempts.append(len(attempts) + 1)
        if len(attempts) == 1 and failure == "failed":
            raise OSError("offline simulated failure")
        ws = Socket(closed=len(attempts) == 1)
        sockets.append(ws)
        return ws

    class Recognizer:
        async def events(self):
            yield {"type": "final", "id": "segment", "text": "我负责测试。"}

    class Client:
        async def send_json(self, result):
            assert result["type"] == "final"

    monkeypatch.setattr(speech, "_connect", connect)
    slot = speech.PreparedVoice()
    slot.prepare()
    await slot.pending
    await pump_output(Client(), Recognizer(), slot)
    await slot.pending
    assert len(attempts) == 2, "终稿应令失效的预连接重新握手"
    async with slot.use() as (chosen, reused):
        assert reused and chosen is sockets[-1]
    await speech.release()
    assert all(ws.closes == 1 for ws in sockets)


@pytest.mark.parametrize("first_delay", [None, 0.26])
async def test_failed_first_handshake_leaves_room_for_one_fresh_connection_and_audio(monkeypatch, first_delay):
    """一次握手卡住，仍须在同一首段预算内恢复。合成正文只允许发送一次。"""
    import asyncio

    attempts, sent, cancelled = [], [], []

    class Remote:
        async def send(self, payload):
            sent.append(json.loads(payload)["header"]["action"])

        async def recv(self):
            if len(sent) == 1:
                return json.dumps({"header": {"event": "task-started"}})
            if len(sent) == 3:
                sent.append("audio")
                await asyncio.sleep(.055)
                return b"audio"
            return json.dumps({"header": {"event": "task-finished"}})

        async def close(self):
            pass

    async def network(*args, **kwargs):
        attempts.append(kwargs["open_timeout"])
        ordinal = len(attempts)
        try:
            if ordinal == 1:
                await asyncio.sleep(first_delay or kwargs["open_timeout"])
            elif ordinal == 2 and first_delay:
                await asyncio.sleep(first_delay)
        except asyncio.CancelledError:
            cancelled.append(ordinal)
            raise
        return Remote()

    monkeypatch.setenv("DASHSCOPE_API_KEY", "local")
    monkeypatch.setattr(speech, "connect", network)
    start = asyncio.get_running_loop().time()
    result = [part async for part in speech.complete_clip("核对了什么？", "技术一面", deadline=.6)]
    assert result == [b"audio"]
    assert len(attempts) == 2 and asyncio.get_running_loop().time() - start < .6
    await speech.release()
    assert cancelled == [2 if first_delay else 1]
    assert sent == ["run-task", "continue-task", "finish-task", "audio"]
    # 并发或后续的普通连接仍有自己的时限。
    async with speech.open_socket("wss://127.0.0.1:9/"):
        pass
    assert attempts[-1] == 3.8


@pytest.mark.parametrize("cancel", [False, True])
async def test_delayed_backup_owns_no_text_and_never_leaks_a_socket(monkeypatch, cancel):
    import asyncio

    sockets = []
    both, gate = asyncio.Event(), asyncio.Event()

    class Remote:
        def __init__(self):
            self.closes = 0

        async def close(self):
            self.closes += 1

    async def connect(endpoint):
        socket = Remote()
        sockets.append(socket)
        if len(sockets) == 2:
            both.set()
        try:
            await gate.wait()
        except asyncio.CancelledError:
            # 取消到达时底层恰好完成握手，仍须关闭。
            pass
        return socket

    monkeypatch.setattr(speech, "_connect", connect)

    async def use():
        token = speech._first_clip_deadline.set(asyncio.get_running_loop().time() + .8)
        try:
            async with speech.open_socket(speech.ENDPOINT) as winner:
                assert winner in sockets
        finally:
            speech._first_clip_deadline.reset(token)

    task = asyncio.create_task(use())
    await asyncio.wait_for(both.wait(), 2)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        gate.set()
        await task
    await speech.release()
    assert [socket.closes for socket in sockets] == [1, 1]
