"""Stream original PCM in the browser capture block size. Preserve all partial and final events."""

import argparse
import itertools
import json
import math
import os
import re
import wave
from array import array
from pathlib import Path

from vosk import KaldiRecognizer, Model, SetLogLevel


def frames(path):
    with wave.open(str(path), "rb") as f:
        assert (f.getframerate(), f.getsampwidth(), f.getnchannels()) == (16000, 2, 1)
        while data := f.readframes(1024):
            value = array("h", data)
            yield (
                data,
                round(math.sqrt(sum(x * x for x in value) / len(value)) / 32768, 5),
            )


def decode(root, model_path):
    cases = json.loads((root / "clips.json").read_text(encoding="utf8"))
    os.chdir(model_path.parent)
    SetLogLevel(-1)
    model = Model(model_path.name)
    with (root / "asr.jsonl").open("x", encoding="utf8") as out:
        for case in cases:
            decode_case(root, case, model, out)


def decode_case(root, case, model, out):
    rec = KaldiRecognizer(model, 16000)
    rec.SetWords(True)
    ms = 0
    events = []
    partial = None
    words = []
    parts = []

    def handle(value, final):
        nonlocal partial
        text = re.sub(
            r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])",
            "",
            value.get("text" if final else "partial", ""),
        ).strip()
        if final:
            partial = None
            if text:
                parts.append(text)
                words.extend(value.get("result", []))
        if text and (final or text != partial):
            events.append([round(ms), text, final])
        if not final:
            partial = text

    levels = []
    crossings = []
    for data, rms in frames(root / "wav" / (case["id"] + "-mic.wav")):
        ms += len(data) / 32
        levels.append(rms)
        samples = array("h", data)
        crossings.append(
            sum((x < 0) != (y < 0) for x, y in itertools.pairwise(samples))
            / len(samples)
        )
        if rec.AcceptWaveform(data):
            handle(json.loads(rec.Result()), True)
        else:
            handle(json.loads(rec.PartialResult()), False)
    handle(json.loads(rec.FinalResult()), True)
    floor = (
        [x for _, x in frames(root / "wav" / (case["id"] + "-floor.wav"))]
        if "other" in case
        else []
    )
    out.write(
        json.dumps(
            {
                "id": case["id"],
                "segments": parts,
                "text": "\n".join(parts),
                "words": words,
                "events": events,
                "rms": levels,
                "crossings": crossings,
                "floor_rms": floor,
            },
            ensure_ascii=False,
        )
        + "\n"
    )
    out.flush()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("model", type=Path)
    a = p.parse_args()
    decode(a.root.resolve(), a.model.resolve())
