"""User-requested second listen to a single mono PCM utterance; audio stays in memory."""

import asyncio
import os
import threading
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from proofpilot.core.auth import get_required_user

router = APIRouter()
_decoder_lock = threading.Lock()
MAX_BYTES = 20 * 16000 * 2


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
