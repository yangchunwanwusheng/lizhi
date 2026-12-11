"""Offline whole-utterance diagnostic. Only text is provided to the interview models."""

import argparse
import json
import time
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx


def run(root, model):
    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model / "model.int8.onnx"),
        tokens=str(model / "tokens.txt"),
        language="zh",
        use_itn=True,
        num_threads=2,
        provider="cpu",
    )
    for folder in [root, root / "reserve"]:
        packets = {
            r["id"]: r
            for r in map(
                json.loads,
                (folder / "voice-packets.jsonl")
                .read_text(encoding="utf8")
                .splitlines(),
            )
        }
        with (
            (folder / "sense-packets.jsonl").open("x", encoding="utf8") as out,
            (folder / "sense-asr.jsonl").open("x", encoding="utf8") as log,
        ):
            for uid, case in packets.items():
                with wave.open(str(folder / "wav" / (uid + "-mic.wav")), "rb") as mic:
                    pcm = (
                        np.frombuffer(
                            mic.readframes(mic.getnframes()), dtype="<i2"
                        ).astype("float32")
                        / 32768
                    )
                t0 = time.monotonic()
                stream = recognizer.create_stream()
                stream.accept_waveform(16000, pcm)
                recognizer.decode_stream(stream)
                text = stream.result.text.strip()
                packet = case["stages"]["before"]
                packet.update(answer=text, history=[])
                log.write(
                    json.dumps(
                        {
                            "id": uid,
                            "text": text,
                            "ms": round((time.monotonic() - t0) * 1000),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                out.write(json.dumps(case, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("model", type=Path)
    a = p.parse_args()
    run(a.root, a.model)
