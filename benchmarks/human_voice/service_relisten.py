"""Send the last editable Vosk segment to the deployed API using the browser word-time window."""

import argparse
import json
import wave
from pathlib import Path

import httpx


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def run(root, base):
    with httpx.Client(base_url=base, timeout=50, trust_env=False) as client:
        auth = client.post("/api/auth/demo")
        auth.raise_for_status()
        client.headers["Authorization"] = "Bearer " + auth.json()["access_token"]
        for folder in (root, root / "reserve"):
            decodes = {r["id"]: r for r in lines(folder / "asr.jsonl")}
            with (folder / "relisten-api.jsonl").open("x", encoding="utf8") as out:
                for case in lines(folder / "voice-packets.jsonl"):
                    uid = case["id"]
                    r = decodes[uid]
                    word_end = len(r["words"])
                    original = r["segments"][-1] if r["segments"] else ""
                    suffix = ""
                    first = word_end
                    while (
                        suffix.replace(" ", "") != original.replace(" ", "") and first
                    ):
                        first -= 1
                        suffix = r["words"][first]["word"] + suffix
                    revised = None
                    status = None
                    if (
                        original
                        and first < word_end
                        and suffix.replace(" ", "") == original.replace(" ", "")
                    ):
                        with wave.open(
                            str(folder / "wav" / (uid + "-mic.wav")), "rb"
                        ) as f:
                            left = max(
                                0, int((r["words"][first]["start"] - 0.12) * 16000)
                            )
                            right = min(
                                f.getnframes(),
                                round((r["words"][-1]["end"] + 0.12) * 16000),
                            )
                            if 0 < right - left <= 320000:
                                f.setpos(left)
                                resp = client.post(
                                    "/api/studio/speech/relisten",
                                    content=f.readframes(right - left),
                                    headers={
                                        "Content-Type": "application/octet-stream"
                                    },
                                )
                                status = resp.status_code
                                if resp.is_success:
                                    revised = resp.json()["text"]
                    out.write(
                        json.dumps(
                            {
                                "id": uid,
                                "segments": r["segments"],
                                "replacement": revised,
                                "status": status,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("url")
    a = p.parse_args()
    run(a.root, a.url)
