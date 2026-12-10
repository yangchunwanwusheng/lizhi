"""Decode mono Huihui WAVs with the same small Chinese Vosk acoustic model as the browser."""

import argparse
import audioop  # Python 3.12, for the SAPI WAV sample-rate conversion
import hashlib
import json
import os
import re
import wave
from pathlib import Path

from vosk import KaldiRecognizer, Model, SetLogLevel


def decode(folder):
    SetLogLevel(-1)
    folder = folder.resolve()
    os.chdir(folder)
    model = Model("model")
    rows = {}
    for path in sorted(folder.glob("*.wav")):
        with wave.open(str(path), "rb") as src:
            if (src.getnchannels(), src.getsampwidth()) != (1, 2):
                raise ValueError(f"expected mono PCM16: {path.name}")
            pcm, _ = audioop.ratecv(
                src.readframes(src.getnframes()), 2, 1, src.getframerate(), 16000, None
            )
        recognizer = KaldiRecognizer(model, 16000)
        segments = []
        for i in range(0, len(pcm), 4000):
            if recognizer.AcceptWaveform(pcm[i : i + 4000]):
                segments.append(json.loads(recognizer.Result())["text"])
        segments.append(json.loads(recognizer.FinalResult())["text"])
        final = [
            re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", s)
            for s in segments
            if s
        ]
        rows[path.stem] = {
            "segments": final,
            "text": "\n".join(final),
            "seconds": len(pcm) / 32000,
            "audio_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    with (folder / "transcripts.json").open("x", encoding="utf8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    decode(parser.parse_args().folder)
