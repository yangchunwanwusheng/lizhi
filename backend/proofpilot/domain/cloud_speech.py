"""只转发本场必要音频和问题。密钥仅在服务端读取，取消时关闭本轮连接。"""

import asyncio
import base64
import json
import logging
import os
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from uuid import uuid4

from websockets.asyncio.client import connect

from proofpilot.core.config import dashscope_url

# https对应wss，http对应ws。本机网关和测试替身可用后者。
_ROOT = "ws" + dashscope_url().removeprefix("http")
ENDPOINT = _ROOT + "/api-ws/v1/inference"
VOICES = {"技术一面": "longxiaoxia_v3", "技术二面": "longsanshu_v3", "综合面": "longanwen_v3"}


SPEAKERS = {
    "技术一面": ("longxiaoxia_v3.1", "你是一位技术面试官，像同事当面讨论问题，语气自然平静，稍微好奇，简短直接。"),
    "技术二面": (
        "longanlang_v3.1",
        "你是技术负责人，和面前的求职者认真讨论工程方案，沉稳利落，语速适中，句尾稍微上扬。",
    ),
    "综合面": ("longanwen_v3.1", "你是招聘经理，一对一沟通，语气平和亲切，留出思考空间，自然发问。"),
}


class SpeechFailure(Exception):
    """仅允许将脱敏原因传至浏览器。"""


def configured():
    return bool(os.getenv("DASHSCOPE_API_KEY", "").strip())


def packet(task_id, action, **payload):
    return json.dumps(
        {"header": {"action": action, "task_id": task_id, "streaming": "duplex"}, "payload": {"input": {}, **payload}},
        ensure_ascii=False,
    )


def event(raw):
    data = json.loads(raw)
    if data["header"]["event"] == "task-failed":
        code = data["header"].get("error_code", "")
        raise SpeechFailure(
            code
            if code
            in (
                "InvalidApiKey",
                "InvalidParameter",
                "Throttling",
                "AccessDenied",
                "ModelNotFound",
                "Forbidden",
                "QuotaExceeded",
            )
            else "provider_failed"
        )
    return data


logger = logging.getLogger(__name__)
# 仅由等待首个可播片段的任务设置，不改变ASR和独立预连接的握手时限。
_first_clip_deadline: ContextVar[float | None] = ContextVar("first_clip_deadline", default=None)
REALTIME = _ROOT + "/api-ws/v1/realtime?model=qwen3-asr-flash-realtime"


async def _connect(endpoint):
    """每次公开握手都走同一鉴权入口。实时首包由调用方共享两次握手机会。"""
    if not configured():
        raise SpeechFailure("not_configured")
    return await connect(
        endpoint,
        additional_headers={"Authorization": "Bearer " + os.environ["DASHSCOPE_API_KEY"].strip()},
        open_timeout=3.8,
        close_timeout=1,
        max_size=2**20,
        max_queue=12,
    )


async def _open_connection(endpoint):
    """只竞争空握手。获选连接独占run-task和正文，任何发送之后均不能重发。"""
    deadline = _first_clip_deadline.get()
    if deadline is None:
        try:
            return await _connect(endpoint)
        except (TimeoutError, OSError) as exc:
            logger.warning("speech.handshake_reopen reason=%s", type(exc).__name__)
            return await _connect(endpoint)

    loop = asyncio.get_running_loop()
    pending = {asyncio.create_task(_connect(endpoint))}
    try:
        # 首握手过慢时保留进度，给备用握手留出机会。健康的慢连接也可以先完成。
        done, _ = await asyncio.wait(pending, timeout=max(0, deadline - loop.time()) * .4)
        if done:
            try:
                return pending.pop().result()
            except (TimeoutError, OSError) as exc:
                logger.warning("speech.handshake_reopen reason=%s", type(exc).__name__)
        if loop.time() >= deadline:
            raise TimeoutError()
        pending.add(asyncio.create_task(_connect(endpoint)))
        while pending:
            done, _ = await asyncio.wait(pending, timeout=max(0, deadline - loop.time()),
                                         return_when=asyncio.FIRST_COMPLETED)
            if not done:
                raise TimeoutError()
            for task in done:
                pending.remove(task)
                try:
                    return task.result()
                except (TimeoutError, OSError):
                    if not pending:
                        raise
    finally:
        for task in pending:
            _retire(task)


@asynccontextmanager
async def open_socket(endpoint):
    ws = await _open_connection(endpoint)
    try:
        yield ws
    finally:
        await ws.close()


# 事件循环对任务只持弱引用。不再使用的连接在后台关闭时，引用留在这里直到关闭结束。
_closing: set[asyncio.Task] = set()


def _retire(handshake: asyncio.Task):
    """接管不再使用的握手。即使取消时才建连成功，也只有这里负责关闭。"""
    handshake.cancel()

    async def close():
        try:
            ws = await handshake
            if ws is not None:
                await ws.close()
        except Exception as exc:
            logger.info("speech.close_later failed=%s", type(exc).__name__)

    task = asyncio.create_task(close())
    _closing.add(task)
    task.add_done_callback(_closing.discard)


async def release():
    """服务退出前收拢当前事件循环的关闭任务。"""
    loop = asyncio.get_running_loop()
    while pending := [t for t in _closing if t.get_loop() is loop and not t.done()]:
        await asyncio.gather(*pending, return_exceptions=True)


async def _handshake(task, seconds):
    """在给定时限内取握手结果。超时就停下这次握手；停下时它恰好已经建成，这条连接关掉。"""
    try:
        done, _ = await asyncio.wait({task}, timeout=seconds)
    except asyncio.CancelledError:
        # use() 已从槽位取走握手，取消等待不会自动取消 asyncio.wait 的子任务。
        _retire(task)
        raise
    if done:
        return None if task.cancelled() else task.result()
    _retire(task)
    # 给旧握手一次处理取消的机会。清理已经由 _retire 接管，不能挤占新握手的时限。
    await asyncio.sleep(0)
    return None


class PreparedVoice:
    """一条已鉴权听写连接最多准备一个播报通道。准备期间不传文本。"""

    def __init__(self):
        self.pending = None
        self.expires = None
        self.closed = False
        self.opened_at = 0.0

    def prepare(self):
        """只准备握手，长停顿后在原连接即将过期时换新。"""
        if self.closed:
            return
        loop = asyncio.get_running_loop()
        if self.pending:
            # 失败或被远端关闭的连接不能占据预热槽位，终稿到达时就重新准备。
            failed = self.pending.done() and (
                self.pending.cancelled()
                or self.pending.result() is None
                or getattr(self.pending.result(), "close_code", None) is not None
            )
            # 收到新终稿后还要等用户交卷和模型追问。剩余两秒的空闲连接常在这期间过期。
            if not failed and self.expires.when() - loop.time() > 2:
                return
            self.discard()
        self.opened_at = loop.time()
        self.pending = asyncio.create_task(self._open())
        self.expires = loop.call_later(9, self.discard)

    async def _open(self):
        try:
            return await _open_connection(ENDPOINT)
        except Exception as exc:
            logger.info("tts.prepare failed=%s", type(exc).__name__)
            return None

    def _take(self):
        if self.expires:
            self.expires.cancel()
            self.expires = None
        task, self.pending = self.pending, None
        return task

    def discard(self):
        if task := self._take():
            _retire(task)

    def close(self):
        self.closed = True
        self.discard()

    @asynccontextmanager
    async def use(self):
        task = self._take()
        ws = None
        if task:
            # 若预连接落后于问答，及时换用新连接。此时还没有合成任务。
            age = asyncio.get_running_loop().time() - self.opened_at
            # 问答期间已经等过的握手时间不再重复等待，仍只会启动一次合成任务。
            ws = await _handshake(task, min(0.85, max(0, 1.25 - age)))
        reused = ws is not None and getattr(ws, "close_code", None) is None
        if not reused:
            ws = await _open_connection(ENDPOINT)
        try:
            yield ws, reused
        finally:
            await ws.close()


@asynccontextmanager
async def stream(kind, params, context=None, *, prepared=None, model=None, refresh_idle=False):
    """云端确认任务才发送内容。仅空闲预连接未获启动回执时，可在原时限内换一次连接。"""
    if not configured():
        raise SpeechFailure("not_configured")
    refreshable = bool(refresh_idle and prepared and kind == "tts" and not context)
    loop = asyncio.get_running_loop()
    # 换连接时旧连接的关闭交给后台任务并记下移交时刻，退出前由_settle收拢，不遗留任务。
    closing = {}
    try:
        async with AsyncExitStack() as stack:
            for attempt in range(2 if refreshable else 1):
                tid = uuid4().hex
                slot = prepared if not attempt else None
                connection = await stack.enter_async_context(slot.use() if slot else open_socket(ENDPOINT))
                remote, reused = connection if slot else (connection, False)
                await remote.send(
                    packet(
                        tid,
                        "run-task",
                        task_group="audio",
                        task=kind,
                        function="recognition" if kind == "asr" else "SpeechSynthesizer",
                        model=model or ("fun-asr-realtime" if kind == "asr" else "cosyvoice-v3-flash"),
                        parameters=params,
                        input=context or {},
                    )
                )
                can_refresh = refreshable and reused and not attempt
                try:
                    response = await asyncio.wait_for(remote.recv(), 0.75 if can_refresh else 7)
                except TimeoutError:
                    if not can_refresh:
                        raise
                    logger.warning("tts.refresh_idle reason=start_timeout")
                    # 旧连接的关闭握手可能慢于新连接的握手。此时还没有送出文本，两件事重叠进行。
                    task = asyncio.create_task(stack.pop_all().aclose())
                    closing[task] = loop.time()
                    continue
                if event(response)["header"]["event"] != "task-started":
                    raise SpeechFailure("unavailable")
                # 离开等待区后，任何发送、合成或取消异常均不可再进循环。
                yield remote, tid
                return
    finally:
        await _settle(closing)


async def _settle(closing):
    """等待移交出去的关闭任务并收拢异常。本协程再次被取消时取消关闭并等它结束，不留后台任务。"""
    for task, handed in closing.items():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        except Exception as exc:
            logger.info("tts.refresh_close failed=%s", type(exc).__name__)
        else:
            logger.info("tts.refresh_close ms=%d", round((asyncio.get_running_loop().time() - handed) * 1000))


class SpeechDecoder:
    """百炼MP3帧只在已鉴权的服务端解码一次。浏览器接收连续24kHz单声道PCM。"""

    def __init__(self):
        import av

        self.decoder = av.CodecContext.create("mp3", "r")
        self.resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
        self.header = bytearray()
        self.started = False

    def feed(self, data: bytes, *, end: bool = False) -> bytes:
        if not self.started:
            self.header.extend(data)
            if len(self.header) < 10:
                if end:
                    raise SpeechFailure("incomplete_audio")
                return b""
            offset = 0
            if self.header.startswith(b"ID3"):
                # ID3v2使用四个7位字节存储标签长度，不能当作有声帧交给解码器。
                size = self.header[6:10]
                if any(v > 127 for v in size):
                    raise SpeechFailure("invalid_audio")
                offset = 10 + sum(n << (7 * (3 - i)) for i, n in enumerate(size))
                if offset > 65536:
                    raise SpeechFailure("invalid_audio")
                if len(self.header) < offset:
                    if end:
                        raise SpeechFailure("incomplete_audio")
                    return b""
            data = bytes(self.header[offset:])
            self.header.clear()
            self.started = True
        result = bytearray()
        for part in self.decoder.parse(data):
            for frame in self.decoder.decode(part):
                for item in self.resampler.resample(frame):
                    result.extend(bytes(item.planes[0])[: item.samples * 2])
        return bytes(result)


def initial_padding(pcm: bytes | bytearray) -> int:
    """仅跳过首包里开口前的极低电平样本，保留12ms前沿及至少320ms播放缓冲。"""
    # 解码为24kHz单声道s16。角色之间的开口延迟不同，首160ms始终很轻或短包均保留。
    per_ms = 24
    available = min(96 * per_ms, len(pcm) // 2 - 320 * per_ms)
    if available <= 0:
        return 0
    for i, sample in enumerate(memoryview(pcm).cast("h")[: 160 * per_ms]):
        if abs(sample) > 8:
            return max(0, min(available, i - 12 * per_ms)) * 2
    return 0


async def synthesize(text, role, *, prepared=None, continuous=False, buffered=False, refresh_idle=False, instruction=""):
    """保留原始PCM和整段MP3接口，实时面试解码出可播窗口就开始传输。"""
    model = os.getenv("STUDIO_TTS_MODEL") or "qwen-audio-3.1-tts-flash"
    params = {"format": "pcm", "sample_rate": 24000, "volume": 55}
    if model == "qwen-audio-3.1-tts-flash":
        voice, manner = SPEAKERS.get(role, SPEAKERS["技术一面"])
        params.update(voice=voice, instruction=instruction or manner)
    elif model == "cosyvoice-v3-flash":
        params.update(voice=VOICES.get(role, VOICES["技术一面"]), rate=1.02)
    else:
        raise SpeechFailure("unknown_tts_model")
    clip = bytearray()
    decoder = SpeechDecoder() if buffered else None
    # 24kHz单声道16位，约320ms可覆盖连续包间的抖动，通常第一个完整云包即可开播。
    initial_bytes = 24000 * 2 * 320 // 1000
    sent = False
    received = 0
    if continuous or buffered:
        params.update(format="mp3", bit_rate=64)
    async with stream("tts", params, prepared=prepared, model=model, refresh_idle=refresh_idle) as (remote, tid):
        await remote.send(packet(tid, "continue-task", input={"text": text}))
        await remote.send(packet(tid, "finish-task"))
        while True:
            msg = await asyncio.wait_for(remote.recv(), 10)
            if isinstance(msg, bytes):
                if continuous or buffered:
                    received += len(msg)
                    if received > 4 * 1024 * 1024:
                        raise SpeechFailure("clip_too_long")
                    clip.extend(decoder.feed(msg) if decoder else msg)
                    if decoder and clip and (sent or len(clip) >= initial_bytes):
                        if not sent:
                            del clip[: initial_padding(clip)]
                        yield bytes(clip)
                        clip.clear()
                        sent = True
                else:
                    yield msg
            elif event(msg)["header"]["event"] == "task-finished":
                if decoder:
                    clip.extend(decoder.feed(b"", end=True))
                if continuous or buffered:
                    if not clip and not sent:
                        raise SpeechFailure("empty_audio")
                    if clip:
                        yield bytes(clip)
                return


async def complete_clip(text, role, *, prepared=None, buffered=False, deadline=4.2):
    """等待一次合成的首个可播片段，并在退出时释放连接。"""
    audio = synthesize(text, role, prepared=prepared, continuous=True, buffered=buffered, refresh_idle=True)
    # create_task复制上下文，调用方以及其他并发请求不继承这次播报的时限。
    loop = asyncio.get_running_loop()
    until = loop.time() + deadline
    token = _first_clip_deadline.set(until)
    try:
        first = asyncio.create_task(anext(audio))
    finally:
        _first_clip_deadline.reset(token)
    try:
        ready, _ = await asyncio.wait({first}, timeout=max(0, until - loop.time()))
        if not ready:
            raise TimeoutError()
        yield first.result()
        if buffered:
            async for chunk in audio:
                yield chunk
    finally:
        if not first.done():
            first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        await audio.aclose()


STREAMING_MODEL = "qwen-audio-3.1-asr-flash-streaming"
# 固定面试背景和公开术语。音频连接不携带简历、公司、岗位、项目名称或此前的回答。
TECH_CONTEXT = "中文技术岗位面试，讨论项目个人分工、应用开发、系统设计、代码验证、团队合作和职业选择。"
DATA_TERMS = ("消费端", "主库", "从库")


def session_terms(plan: dict | None) -> tuple[str, ...]:
    """只从本场冻结的源码、实战安排和档案原词选择固定词，不按岗位名猜测。"""
    if not plan:
        return ()
    material = plan.get("material") or {}
    for stage in plan.get("stages", []):
        source = stage.get("id") == "project" and (stage.get("probe") or material.get("scan_id"))
        if source or stage.get("id") in {"code", "vibe"}:
            return DATA_TERMS
    dossier = material.get("dossier") or {}
    fields = [material.get("claim"), dossier.get("skills"), dossier.get("jd")]
    for project in dossier.get("projects", []):
        fields.extend(project.get(key) for key in ("name", "contribution", "stack", "result", "quote"))
    return tuple(word for word in DATA_TERMS if any(isinstance(value, str) and word in value for value in fields))


def streaming_parameters(selected: tuple[str, ...] = ()):
    """保留通用技术词，仅把命中的公开固定词加入本次听写。"""
    terms = (
        "Python FastAPI Java TypeScript Redis MySQL PostgreSQL Docker SDK API MCP RAG Agent "
        "openJiuwen 数据库 事务 回滚 幂等 幂等键 租户 重试 消息队列 唯一约束 请求号 检索 召回率 向量索引 内容指纹"
    ).split()
    vocabulary = {term: 4 for term in terms}
    # 仅用固定的工程词纠正高频同音误识，绝不在识别结果中直接替换用户原话。
    vocabulary.update({word: 50 for word in ["幂等键", "幂等", "入队", "检索", "并发冲突", "原版", "改版"]})
    vocabulary.update({word: 50 for word in DATA_TERMS if word in selected})
    return {
        "format": "pcm",
        "sample_rate": 16000,
        "max_sentence_silence": 350,
        "heartbeat": True,
        "intermediate_result_enabled": True,
        "vocabulary": vocabulary,
    }


def recognition(terms=""):
    context = {"context": [{"role": "user", "content": [{"type": "input_text", "text": terms[:350]}]}]} if terms else {}
    return stream(
        "asr",
        {
            "format": "pcm",
            "sample_rate": 16000,
            "max_sentence_silence": 850,
            "semantic_punctuation_enabled": False,
            "heartbeat": True,
        },
        context,
    )


def transcript(msg):
    data = event(msg)
    sentence = data.get("payload", {}).get("output", {}).get("sentence") or {}
    if not sentence.get("heartbeat") and (sentence.get("text") or sentence.get("sentence_end")):
        identifier = sentence.get("sentence_id")
        begin = sentence.get("begin_time")
        return {
            "id": f"s{identifier}" if identifier is not None else (f"t{begin}" if begin is not None else None),
            "type": "final" if sentence.get("sentence_end") else "partial",
            "text": sentence.get("text") or "",
            "begin": sentence.get("begin_time"),
            "end": sentence.get("end_time"),
        }
    return None


def _message(kind, **values):
    return json.dumps({"type": kind, "event_id": uuid4().hex, **values}, ensure_ascii=False)


def realtime_event(raw):
    """稳定前缀和可变末尾合成字幕。仅 completed 可以交给回合控制器。"""
    packet = json.loads(raw)
    event_type = packet.get("type")
    uid = packet.get("item_id")
    if event_type in {"error", "conversation.item.input_audio_transcription.failed"}:
        raise SpeechFailure("recognition_failed")
    if event_type == "input_audio_buffer.speech_started":
        return {"type": "start", "id": uid}
    if event_type == "input_audio_buffer.speech_stopped":
        return {"type": "end", "id": uid}
    if event_type == "conversation.item.input_audio_transcription.text":
        return {"type": "partial", "text": (packet.get("text") or "") + (packet.get("stash") or ""), "id": uid}
    if event_type == "conversation.item.input_audio_transcription.completed":
        return {"type": "final", "text": packet.get("transcript") or "", "id": uid}
    return None


class Recognizer:
    """把同一条16kHz音频流交给配置的一个识别服务。"""

    def __init__(self, remote, task=None):
        self.remote, self.task = remote, task

    async def push(self, frame):
        await self.remote.send(
            frame if self.task else _message("input_audio_buffer.append", audio=base64.b64encode(frame).decode("ascii"))
        )

    async def finish(self):
        await self.remote.send(packet(self.task, "finish-task") if self.task else _message("session.finish"))

    async def events(self):
        async for raw in self.remote:
            result = transcript(raw) if self.task else realtime_event(raw)
            if result:
                yield result


@asynccontextmanager
async def listen_stream(terms, *, selected: tuple[str, ...] = ()):
    model = os.getenv("STUDIO_ASR_MODEL") or STREAMING_MODEL
    if model == STREAMING_MODEL:
        context = {"context": [{"role": "user", "content": [{"type": "input_text", "text": TECH_CONTEXT}]}]}
        async with stream("asr", streaming_parameters(selected), context, model=model) as (remote, tid):
            yield Recognizer(remote, tid)
        return
    if model == "fun-asr-realtime":
        async with recognition(terms) as (remote, tid):
            yield Recognizer(remote, tid)
        return
    if model != "qwen3-asr-flash-realtime":
        raise SpeechFailure("unknown_asr_model")
    async with open_socket(REALTIME) as remote:
        await remote.send(
            _message(
                "session.update",
                session={
                    "input_audio_format": "pcm",
                    "sample_rate": 16000,
                    "input_audio_transcription": {"language": "zh"},
                    "turn_detection": {"type": "server_vad", "threshold": 0.0, "silence_duration_ms": 520},
                },
            )
        )
        async with asyncio.timeout(4):
            while True:
                response = json.loads(await remote.recv())
                if response.get("type") == "session.updated":
                    break
                if response.get("type") != "session.created":
                    raise SpeechFailure("setup_failed")
        yield Recognizer(remote)
