"""用户主动开启的复听与中文参考音频生成，音频仅在内存中处理。"""

import asyncio
import io
import os
import re
import sys
import threading
import wave
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from proofpilot.core.auth import get_required_user
from proofpilot.domain import guide

router = APIRouter()
_decoder_lock = threading.Lock()
MAX_BYTES = 20 * 16000 * 2
_render_slots = threading.BoundedSemaphore(2)


class RenderRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1500, pattern=r"\S")
    voice: Literal["native", "english", "neural", "melo", "steady"] = "native"
    speed: Literal["normal", "slow", "fast"] = "normal"


_neural_slot = threading.BoundedSemaphore(1)


@lru_cache(maxsize=1)
def _system_voices() -> tuple[bool, bool]:
    """只向界面提供SAPI实际枚举到的音色。部分Windows部署未安装中文语音包。"""
    if sys.platform != "win32":
        return False, False
    try:
        import pythoncom
        from win32com.client import dynamic
    except ImportError:
        return False, False
    pythoncom.CoInitialize()
    try:
        speaker = dynamic.Dispatch("SAPI.SpVoice")
        native = bool(speaker.GetVoices("Language=804").Count)
        english = bool(speaker.GetVoices("Language=409").Count)
        del speaker
        return native, english
    except pythoncom.com_error:
        return False, False
    finally:
        pythoncom.CoUninitialize()


@router.get("/speech/voices", dependencies=[Depends(get_required_user)])
def speech_voices():
    """只报告本部署的语音能力，不返回模型文件路径。"""
    native, english = _system_voices()
    return {
        "native": native,
        "english": english,
        "neural": _neural_files() is not None,
        "melo": _neural_files(melo=True) is not None,
    }


@router.post("/speech/render", dependencies=[Depends(get_required_user)])
def render_question(body: RenderRequest):
    """独立合成每段题干，清理本轮输出流，不把文本交给解释器。"""
    spoken = guide.honest(body.text)
    if spoken != body.text:
        body = body.model_copy(update={"text": spoken or guide.CONTINUE[body.voice == "english"]})
    neural = body.voice in {"neural", "melo", "steady"}
    slot = _neural_slot if neural else _render_slots
    if not slot.acquire(blocking=False):
        raise HTTPException(429, "朗读引擎繁忙，请稍后再试。")
    try:
        rate, pcm = _synthesize_neural(body) if neural else _synthesize_native(body)
    finally:
        slot.release()
    if not pcm or len(pcm) % 2:
        raise HTTPException(502, "未能生成本轮朗读音频。")
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(pcm)
    return Response(out.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


def _synthesize_native(body):
    """通过SAPI直接输出16kHz单声道，禁止把题面解析为XML或SSML。"""
    native, english = _system_voices()
    if not (english if body.voice == "english" else native):
        raise HTTPException(503, "当前部署未安装所选的系统音色，请选择其他音色。")
    import pythoncom
    from win32com.client import dynamic

    pythoncom.CoInitialize()
    try:
        speaker = dynamic.Dispatch("SAPI.SpVoice")
        voices = speaker.GetVoices("Language=409" if body.voice == "english" else "Language=804")
        if not voices.Count:
            raise HTTPException(503, "部署机没有所选语种的朗读音色。")
        speaker.Voice = voices.Item(0)
        speaker.Rate = {"normal": 0, "slow": -2, "fast": 2}[body.speed]
        fmt = dynamic.Dispatch("SAPI.SpAudioFormat")
        fmt.Type = 18  # SAFT16kHz16BitMono
        stream = dynamic.Dispatch("SAPI.SpMemoryStream")
        stream.Format = fmt
        speaker.AudioOutputStream = stream
        speaker.Speak(body.text, 1 | 16)  # SVSFlagsAsync | SVSFIsNotXML
        if not speaker.WaitUntilDone(15000):
            speaker.Speak("", 2 | 16)
            raise HTTPException(504, "题干朗读生成超时。")
        pcm = bytes(stream.GetData())
        del speaker, voices, fmt, stream
        return 16000, pcm
    except pythoncom.com_error as exc:
        raise HTTPException(502, "系统音色暂不可用，请检查语音设备。") from exc
    finally:
        pythoncom.CoUninitialize()


def _neural_files(*, melo=False):
    folder = os.environ.get("INTERVIEW_MELO_DIR" if melo else "INTERVIEW_KOKORO_DIR")
    if not folder or find_spec("sherpa_onnx") is None or find_spec("numpy") is None:
        return None
    required = (
        "voices.bin",
        "tokens.txt",
        "lexicon-zh.txt",
        "lexicon-us-en.txt",
        "date-zh.fst",
        "number-zh.fst",
        "phone-zh.fst",
    )
    root = Path(folder)
    if melo:
        required = (
            "model.onnx",
            "tokens.txt",
            "lexicon.txt",
            "phone.fst",
            "date.fst",
            "number.fst",
            "new_heteronym.fst",
        )
    elif not (root / "espeak-ng-data").is_dir() or not any(
        (root / name).is_file() for name in ("model.onnx", "model.int8.onnx")
    ):
        return None
    if not all((root / name).is_file() for name in required):
        return None
    if sys.platform == "win32" and not str(root).isascii():
        # Windows版FST读取器不支持某些非ASCII绝对路径。工作目录下的资源可以安全地用相对路径加载。
        try:
            root = root.resolve().relative_to(Path.cwd())
        except ValueError:
            return None
        if not str(root).isascii():
            return None
    if "," in str(root):
        return None
    return root


@lru_cache(maxsize=2)
def _neural_model(root, melo):
    """模型只驻留在服务进程中，语音和问题不缓存。"""
    import sherpa_onnx as sherpa

    if melo:
        # This Chinese-English release contains the full FP32 model and a non-runnable LFS pointer for INT8.
        vits = sherpa.OfflineTtsVitsModelConfig(
            model=str(root / "model.onnx"),
            lexicon=str(root / "lexicon.txt"),
            tokens=str(root / "tokens.txt"),
            noise_scale_w=0.35,
        )
        return sherpa.OfflineTts(
            sherpa.OfflineTtsConfig(
                model=sherpa.OfflineTtsModelConfig(vits=vits, num_threads=4, provider="cpu", debug=False),
                rule_fsts=",".join(
                    str(root / (kind + ".fst")) for kind in ("phone", "date", "number", "new_heteronym")
                ),
                silence_scale=0.32,
            )
        )
    model = "model.int8.onnx" if (root / "model.int8.onnx").is_file() else "model.onnx"
    config = sherpa.OfflineTtsKokoroModelConfig(
        model=str(root / model),
        voices=str(root / "voices.bin"),
        tokens=str(root / "tokens.txt"),
        data_dir=str(root / "espeak-ng-data"),
        lang="zh",
        lexicon=",".join(str(root / name) for name in ("lexicon-zh.txt", "lexicon-us-en.txt")),
    )
    return sherpa.OfflineTts(
        sherpa.OfflineTtsConfig(
            model=sherpa.OfflineTtsModelConfig(kokoro=config, num_threads=4, provider="cpu", debug=False),
            rule_fsts=",".join(str(root / (kind + "-zh.fst")) for kind in ("phone", "date", "number")),
            silence_scale=0.25,
        )
    )


def _change_tempo(samples, rate: int, speed: str):
    """用保留音高的时间伸缩区分三档语速，避免朗读模型随机生成的停顿盖过语速差。"""
    if speed == "normal":
        return samples
    from fractions import Fraction

    import av
    import numpy as np

    graph = av.filter.Graph()
    clock = Fraction(1, rate)
    source = graph.add_abuffer(sample_rate=rate, format="flt", layout="mono", time_base=clock)
    tempo = graph.add("atempo", args={"slow": "0.82", "fast": "1.18"}[speed])
    sink = graph.add("abuffersink")
    source.link_to(tempo)
    tempo.link_to(sink)
    graph.configure()
    audio = av.AudioFrame.from_ndarray(
        np.ascontiguousarray(samples[None, :], dtype=np.float32), format="flt", layout="mono"
    )
    audio.sample_rate = rate
    audio.pts = 0
    audio.time_base = clock
    source.push(audio)
    source.push(None)
    pieces = []
    while True:
        try:
            pieces.append(sink.pull().to_ndarray().reshape(-1))
        except av.error.EOFError:
            break
    if not pieces:
        raise HTTPException(502, "朗读时长不足，未能调整语速。")
    return np.concatenate(pieces)


def _synthesize_neural(body):
    """限制单次合成长度。核对语意的提示和后续问题分别生成，保持准确的时间边界。"""
    melo = body.voice == "melo"
    folder = _neural_files(melo=melo)
    if not folder:
        raise HTTPException(503, "当前部署未安装本机神经音色。")
    if len(body.text) > 240:
        raise HTTPException(422, "单段神经朗读最多240个字符，请缩短或选择快速朗读。")
    text = re.sub(r"(?<![\d.])(\d+(?:\.\d+)?)\s*[%％]", r"百分之\1", body.text)
    try:
        import numpy as np

        voice = _neural_model(folder, melo)
        speaker = {"melo": 0, "neural": 7, "steady": 58}[body.voice]
        if speaker >= voice.num_speakers:
            raise HTTPException(503, "当前语音模型缺少这个音色，请选择其他音色。")
        audio = voice.generate(text, sid=speaker, speed=0.94 if melo else 1.05)
        samples = np.asarray(audio.samples)
        if samples.size:
            samples = _change_tempo(samples, audio.sample_rate, body.speed)
    except (ImportError, RuntimeError, ValueError, OSError) as exc:
        raise HTTPException(503, "本机神经音色不可用，请检查部署或选择其他音色。") from exc
    if not samples.size or not np.isfinite(samples).all() or np.max(np.abs(samples)) < 0.001:
        raise HTTPException(502, "当前音色未能读出题目，请选用快速朗读。")
    # Make audition and playback use the same bounded level. Retain pauses and relative word emphasis.
    power = float(np.sqrt(np.mean(samples**2)))
    peak = float(np.max(np.abs(samples)))
    gain = min(1.9, 0.98 / peak, 0.056 / max(power, 1e-5))
    pcm = np.clip(samples * gain, -1.0, 1.0) * 32000
    return audio.sample_rate, pcm.astype("<i2").tobytes()


@lru_cache(maxsize=1)
def _recognizer():
    folder = os.environ.get("INTERVIEW_SENSEVOICE_DIR")
    if not folder or not all((Path(folder) / f).is_file() for f in ("tokens.txt", "model.int8.onnx")):
        raise HTTPException(503, "此部署尚未配置中文复听模型。")
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise HTTPException(503, "此部署尚未安装中文复听组件。") from exc
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(Path(folder) / "model.int8.onnx"),
        tokens=str(Path(folder) / "tokens.txt"),
        language="zh",
        use_itn=True,
        num_threads=2,
        provider="cpu",
    )


def _decode(pcm: bytearray) -> str:
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    # Word-aligned browser slices have little silence for the offline acoustic encoder.
    with _decoder_lock:
        recognizer = _recognizer()
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, np.pad(samples, (2560, 4000)))
        recognizer.decode_stream(stream)
        return stream.result.text.strip()


@router.post("/speech/relisten", dependencies=[Depends(get_required_user)])
async def relisten(request: Request):
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "需要16kHz单声道、小端16位PCM。")
    pcm = bytearray()
    async for chunk in request.stream():
        if len(pcm) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "每次最多复听20秒。")
        pcm.extend(chunk)
    if not pcm or len(pcm) % 2:
        raise HTTPException(422, "录音片段为空或不完整。")
    text = await asyncio.to_thread(_decode, pcm)
    return {"text": text}
