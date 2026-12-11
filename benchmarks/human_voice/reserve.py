"""Select previously unused utterances and a second set of executable projects without ASR or model outputs."""

import argparse
import json
import random
import re
import shutil
from pathlib import Path

import cases

import corpus

SPOKEN = [
    (
        "1012",
        4,
        20,
        54,
        "repair",
        "说话人最后指购买保险的哪个渠道？",
        "社区|社会",
        "公司交",
    ),
    (
        "1012",
        6,
        20,
        58,
        "repair",
        "最后想区分哪两种成长环境？",
        "城市&农村|市区&农村",
        "",
    ),
    (
        "1012",
        7,
        20,
        72,
        "repair",
        "说话人最后把这个比赛叫作什么？",
        "表演赛",
        "不是表演",
    ),
    (
        "1012",
        10,
        20,
        24,
        "repair",
        "说话人后来怎样描述水的位置？",
        "水在城里|水在城",
        "在城里游",
    ),
    (
        "1102",
        9,
        24,
        13,
        "repair",
        "说话人最后给出的换工作理由是什么？",
        "发展空间有限|更有挑战",
        "工作不好",
    ),
    (
        "1012",
        6,
        20,
        54,
        "repair",
        "说话人把这个比例说到多大？",
        "占大数|大多数|大部分",
        "百分之百",
    ),
    ("1012", 9, 19, 23, "term", "提到了哪两种可以送餐的设备？", "机器人&无人机", ""),
    ("1012", 9, 19, 29, "term", "说话人想用什么设备查找商场目的地？", "机器人", ""),
    ("1012", 9, 20, 65, "term", "餐馆把菜放在哪种设备上？", "机器人", ""),
    (
        "1102",
        4,
        24,
        26,
        "term",
        "说话人家里有哪些智能设备？",
        "音响&扫地机器人|音箱&扫地机器人",
        "",
    ),
    ("1102", 5, 24, 27, "term", "说话人列举了哪些科幻模型？", "星际飞船&机器人", ""),
]
PROJECTS = [
    (
        "文本归档",
        "x.strip('ab')",
        "x.removeprefix('ab')",
        "green",
        "abdataab",
        "dat",
        "dataab",
    ),
    ("票号解析", "int(x, 16)", "int(x, 10)", "7", "12", 18, 12),
    ("取整展示", "round(x)", "int(x)", 2.1, 3.8, 4, 3),
    (
        "重叠计数",
        "x.count('aa')",
        "sum(x.startswith('aa', i) for i in range(len(x)))",
        "baab",
        "aaa",
        1,
        2,
    ),
    (
        "集合汇总",
        "sorted(set(x))",
        "list(dict.fromkeys(x))",
        [1, 2],
        [2, 1, 2],
        [1, 2],
        [2, 1],
    ),
    ("温度刻度", "x // 3", "int(x / 3)", 6, -2, -1, 0),
]


def freeze(source, dest):
    dest.mkdir()
    shutil.copytree(source / "TXT", dest / "TXT")
    previous = {
        r["id"] for r in json.loads((source / "clips.json").read_text(encoding="utf8"))
    }
    annotations = corpus.annotations(dest)
    clips = []
    for family, session, speaker, line, kind, question, correct, obsolete in SPOKEN:
        stem = f"A{family}_S{session:04}_0_G{speaker:04}"
        turn = next(r for r in annotations[stem] if r["line"] == line)
        clips.append(
            dict(
                **turn, kind=kind, question=question, correct=correct, obsolete=obsolete
            )
        )
    pools = {"yield": [], "hold": []}
    for stem, channel in annotations.items():
        if stem.startswith("A1091"):
            continue
        partner = next(
            k
            for k in annotations
            if k != stem and k.rsplit("_", 1)[0] == stem.rsplit("_", 1)[0]
        )
        for t in channel:
            if f"{stem}-{t['line']}-overlap" in previous:
                continue
            for other in annotations[partner]:
                if (
                    other["start"] + 0.5 >= t["start"]
                    or other["end"] - t["start"] < 0.32
                ):
                    continue
                s = re.sub(r"[^\u3400-\u9fff]", "", t["reference"])
                if (
                    re.fullmatch(r"(?:嗯|啊|对|哦|是|好|的)+", s)
                    and t["end"] < other["end"] - 0.1
                ):
                    action = "hold"
                elif (
                    len(s) >= 6
                    and t["end"] > other["end"] + 0.45
                    and t["end"] - t["start"] <= 15
                ):
                    action = "yield"
                else:
                    continue
                pools[action].append(
                    dict(
                        **t,
                        kind="overlap",
                        goal=action,
                        other=partner,
                        other_start=other["start"],
                        other_end=other["end"],
                    )
                )
                break
    for goal, pool in pools.items():
        random.Random("reserve-12-11:" + goal).shuffle(pool)
        clips.extend(pool[:12])
    for t in clips:
        t.update(split="holdout", id=f"{t['stem']}-{t['line']}-{t['kind']}")
    assert not previous.intersection(t["id"] for t in clips)
    corpus.dump(dest / "clips.json", clips)
    cases.freeze(dest, PROJECTS)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    a = p.parse_args()
    freeze(a.source, a.dest)
