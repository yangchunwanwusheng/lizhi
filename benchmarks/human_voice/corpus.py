"""Freeze annotated turns before decoding; fetch 16-kHz PCM byte ranges from the pinned release."""

import argparse
import concurrent.futures
import hashlib
import json
import random
import re
import struct
import time
import wave
from collections import defaultdict
from pathlib import Path

import httpx

REPO = "MagicDataTech/multi-stream-spontaneous-conversation-training-datasets_chinese"
REV = "156a68949f65c084ea04710825d21dbdb4ae6519"
BASE = f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/"
# Positions in the publisher's annotation files. Selection precedes any ASR.
# Keywords are scoring references and are never included in the question or ASR.
SPEECH = [
    (
        "1091",
        4,
        22,
        5,
        "repair",
        "你最后认为这个现象覆盖多少人？",
        "大多数|很多|多数",
        "每一家|每个人",
    ),
    ("1091", 13, 22, 44, "repair", "说话人最后怎样描述运输数量？", "一车|车厢", "一箱"),
    ("1091", 11, 21, 14, "term", "你提到了哪些改善观影体验的技术？", "环绕", ""),
    ("1091", 11, 22, 46, "term", "说话人提到的硬件是什么？", "芯片", ""),
    (
        "1012",
        7,
        20,
        53,
        "repair",
        "最后说的是哪一个乒乓球项目？",
        "男女混双|混合双打",
        "男子混双",
    ),
    ("1012", 6, 20, 28, "repair", "最后采用什么说法描述这种日常行为？", "礼貌", "礼数"),
    (
        "1012",
        10,
        20,
        23,
        "repair",
        "说话人最后把这个地方叫作什么？",
        "一条街|一条长街",
        "夜市",
    ),
    (
        "1012",
        8,
        20,
        23,
        "repair",
        "说话人最终是否把范围限定于父母？",
        "不一定|不绝对|不能那么绝对|不局限|不只是|也可能不是",
        "肯定是父母",
    ),
    (
        "1012",
        11,
        20,
        21,
        "repair",
        "说话人最终觉得续航变化幅度怎样？",
        "缩短的很多|缩短很多|缩短得很多|明显缩短|大幅|缩短得多",
        "缩短一些",
    ),
    ("1012", 7, 20, 31, "repair", "这次描述中是哪一类积水？", "外涝", "内涝"),
    (
        "1012",
        9,
        20,
        22,
        "term",
        "说话人举了哪些车上的技术例子？",
        "自动驾驶&自动停车|自动驾驶&自动泊车",
        "",
    ),
    (
        "1012",
        9,
        20,
        25,
        "term",
        "说的是哪种功能对新手有帮助？",
        "自动泊车|自动停车",
        "",
    ),
    ("1012", 9, 19, 13, "term", "说的是哪项行驶技术？", "无人驾驶|自动驾驶", ""),
    ("1102", 7, 24, 16, "term", "请接着说出提到的两种技术。", "虚拟现实&人工智能", ""),
    ("1102", 8, 23, 15, "term", "教育应用里说到哪两类技术？", "人工智能&大数据", ""),
    ("1102", 9, 23, 21, "term", "请接着谈所列举的新兴技术领域。", "云计算&物联网", ""),
    (
        "1102",
        9,
        24,
        30,
        "term",
        "说话人举了哪些编程语言？",
        "python&c++|派森&c++|python&c加加|派森&c加加",
        "",
    ),
    (
        "1102",
        8,
        24,
        11,
        "term",
        "说话人提到的教育平台是哪一种？",
        "在线教育|互联网教育",
        "",
    ),
]


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def annotations(root):
    by_stem = {}
    for f in sorted((root / "TXT").glob("*.txt")):
        turns = []
        for i, line in enumerate(f.read_text(encoding="utf-8-sig").splitlines(), 1):
            m = re.match(r"\[([\d.]+),([\d.]+)\]\s+(G\d+)\s+\S+\s+(.+)", line)
            if m:
                turns.append(
                    {
                        "stem": f.stem,
                        "line": i,
                        "speaker": m[3],
                        "start": float(m[1]),
                        "end": float(m[2]),
                        "reference": m[4],
                    }
                )
        by_stem[f.stem] = turns
    return by_stem


def freeze(root):
    turns = annotations(root)
    records = []
    for family, session, speaker, line, kind, question, correct, obsolete in SPEECH:
        stem = f"A{family}_S{session:04}_0_G{speaker:04}"
        entry = next(t for t in turns[stem] if t["line"] == line)
        records.append(
            dict(
                **entry,
                kind=kind,
                question=question,
                correct=correct,
                obsolete=obsolete,
            )
        )
    pools = defaultdict(list)
    for stem, channel in turns.items():
        partner = next(
            f
            for f in turns
            if f != stem and f.rsplit("_", 1)[0] == stem.rsplit("_", 1)[0]
        )
        for t in channel:
            for other in turns[partner]:
                overlap = other["end"] - t["start"]
                if other["start"] + 0.5 >= t["start"] or overlap < 0.32:
                    continue
                txt = re.sub(r"[^\u3400-\u9fff]", "", t["reference"])
                if (
                    re.fullmatch(r"(?:嗯|啊|对|哦|是|好|的)+", txt)
                    and t["end"] < other["end"] - 0.1
                ):
                    goal = "hold"
                elif (
                    len(txt) >= 6
                    and t["end"] > other["end"] + 0.45
                    and t["end"] - t["start"] <= 15
                ):
                    goal = "yield"
                else:
                    continue
                pools[(stem[:5], goal)].append(
                    dict(
                        **t,
                        kind="overlap",
                        goal=goal,
                        other=partner,
                        other_start=other["start"],
                        other_end=other["end"],
                    )
                )
    for (family, _), candidates in sorted(pools.items()):
        random.Random("20261210:" + family + _).shuffle(candidates)
        records.extend(candidates[: 8 if family == "A1091" else 12])
    for t in records:
        t["id"] = f"{t['stem']}-{t['line']}-{t['kind']}"
        t["split"] = "dev" if t["stem"].startswith("A1091") else "holdout"
    if len({r["id"] for r in records}) != len(records):
        raise ValueError("nonunique clip")
    with (root / "clips.json").open("x", encoding="utf8") as out:
        json.dump(records, out, ensure_ascii=False, indent=2)


def byte_range(client, stem, start, end):
    for attempt in range(3):
        try:
            res = client.get(
                BASE + "WAV/" + stem + ".wav",
                params={"range_id": f"{start}-{end}"},
                headers={"Range": f"bytes={start}-{end}"},
            )
            res.raise_for_status()
            if (
                res.status_code != 206
                or not res.headers["content-range"].startswith(f"bytes {start}-{end}/")
                or len(res.content) != end - start + 1
            ):
                raise ValueError("misaligned range")
            return res.content
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def fetch(root):
    cases = json.loads((root / "clips.json").read_text(encoding="utf8"))
    (root / "wav").mkdir(exist_ok=True)

    def save(t):
        with httpx.Client(follow_redirects=True, timeout=45) as client:
            for name, stem in [("mic", t["stem"])] + (
                [("floor", t["other"])] if "other" in t else []
            ):
                target = root / "wav" / (t["id"] + "-" + name + ".wav")
                if target.exists():
                    continue
                head = byte_range(client, stem, 0, 2047)
                offset = head.index(b"data") + 8
                assert head[:4] == b"RIFF" and struct.unpack_from("<HHI", head, 20) == (
                    1,
                    1,
                    16000,
                )
                left = max(0, round((t["start"] - 0.35) * 16000))
                right = round((t["end"] + 0.85) * 16000)
                pcm = byte_range(
                    client, stem, offset + left * 2, offset + right * 2 - 1
                )
                with wave.open(str(target), "wb") as dst:
                    dst.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    dst.writeframes(pcm)

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(save, cases))
    dump(
        root / "wave-hashes.json",
        {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((root / "wav").glob("*.wav"))
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("command", choices=["freeze", "fetch"])
    a = p.parse_args()
    (freeze if a.command == "freeze" else fetch)(a.root)
