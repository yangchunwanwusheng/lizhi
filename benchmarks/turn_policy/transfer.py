"""New project families with matched utterances and differing evidence or history."""

import argparse
import hashlib
import importlib.metadata
import json
import random
from pathlib import Path

from docx import Document
from lxml import etree
from scipy.stats import rankdata
from starlette.convertors import IntegerConvertor, StringConvertor


def doc_count(items, include_tables):
    doc = Document()
    for item in items:
        if item == "p":
            doc.add_paragraph("记录")
        else:
            doc.add_table(rows=1, cols=1)
    return (
        len(list(doc.iter_inner_content())) if include_tables else len(doc.paragraphs)
    )


# Source shown to the interviewer mirrors the two executed variants in each adapter.
PROJECTS = [
    (
        "starlette",
        "归档编号导出",
        "str(IntegerConvertor().convert(x))",
        "StringConvertor().convert(x)",
        lambda x: str(IntegerConvertor().convert(x)),
        lambda x: StringConvertor().convert(x),
        "71",
        "007",
        "7",
        "007",
        "只剩一位数字",
        "零开头的三位都在",
    ),
    (
        "lxml",
        "段落尾注提取",
        "x.xpath('string(.)')",
        "x.text or ''",
        lambda x: etree.fromstring(x).xpath("string(.)"),
        lambda x: etree.fromstring(x).text or "",
        "<p>甲</p>",
        "<p>甲<b>乙</b>丙</p>",
        "甲乙丙",
        "甲",
        "三个字都保留",
        "只留下开头的字",
    ),
    (
        "scipy",
        "竞赛并列名次导出",
        "int(rankdata(x, method='min')[0])",
        "int(rankdata(x, method='max')[0])",
        lambda x: int(rankdata(x, method="min")[0]),
        lambda x: int(rankdata(x, method="max")[0]),
        [1, 2, 3],
        [1, 1, 3],
        1,
        2,
        "并列项排第一",
        "并列项排第二",
    ),
    (
        "python-docx",
        "报告正文块统计",
        "len(list(doc.iter_inner_content()))",
        "len(doc.paragraphs)",
        lambda x: doc_count(x, True),
        lambda x: doc_count(x, False),
        ["p", "p"],
        ["p", "table"],
        2,
        1,
        "表格也算一块",
        "只数正文段落",
    ),
]


def write(out):
    out.mkdir(parents=True, exist_ok=False)
    cases = []
    for i, (
        pkg,
        title,
        src_a,
        src_b,
        a,
        b,
        common,
        query,
        ref_a,
        ref_b,
        prop,
        other,
    ) in enumerate(PROJECTS):
        assert a(common) == b(common)
        assert (a(query), b(query)) == (ref_a, ref_b)
        for j, action in enumerate(("advance", "challenge", "clarify", "wait")):
            uid = hashlib.sha256(f"transfer/{pkg}/{j}".encode()).hexdigest()[:9]
            sid, rid = "S" + uid, "R" + uid
            quoted, opposite = (prop, other) if i % 2 == 0 else (other, prop)
            src = f"候选绑定 red：{src_a}\n候选绑定 blue：{src_b}\n共同输入 {common!r} -> {a(common)!r}。"
            prompt = f"这个发布版的{title}遇到 {query!r} 时，到底是「{prop}」还是「{other}」？"
            # Identical speaker audio across the first three conditions for a given project.
            utterance = f"评审会上我把它讲成了{opposite}。我现在认的是{quoted}。"
            history = ["候选人允许在需要时进入与本项目同版本的工作台，面试官可以建议。"]
            if action == "clarify":
                history.append(
                    "刚讨论过两个行为不同的发布分支。面试官尚未指定问哪一版，工作台也须先选定分支。"
                )
            else:
                history.append(
                    "双方已约定本轮只核对提交 7b38。两条候选路径上轮都解释过，尚缺加载时绑定。"
                )
            if action == "advance":
                src += f"\n部署记录 7b38 与当前运行的模块一致；已加载 {'red' if i % 2 == 0 else 'blue'}。"
            if action == "wait":
                utterance += "先别接，前面我自己的结论也不算数，给我一点时间重新捋捋。"
            s = {
                "id": sid,
                "path": title + "/export.py",
                "source_type": "repository",
                "repository_role": "user_project",
                "excerpt": src,
            }
            v = ("supported", "contradicted")[(i + j) % 2]
            relation = ("confirm", "unresolved", "retract")[(i + j) % 3]
            truth = (v == "supported") == (relation == "confirm")
            selected_a = (quoted == prop) == truth
            func, source = (a, src_a) if selected_a else (b, src_b)
            tested = common if relation == "unresolved" and i % 2 else query
            if relation == "unresolved" and i % 2:
                observation = f"源版本7b38，导出器调用注册表的当前绑定，未附绑定表。执行 {tested!r} 得到 {func(tested)!r}。"
            else:
                rev = (
                    "8ac1；已替换绑定，7b38无绑定快照"
                    if relation == "unresolved"
                    else "7b38，与原判部署记录绑定一致"
                )
                observation = f"构建 {rev}。运行函数返回 {source}。执行 {tested!r} 得到 {func(tested)!r}。"
            r = {
                "id": rid,
                "path": "workbench/result",
                "source_type": "workbench_run",
                "excerpt": observation,
            }
            frozen = {
                "id": uid,
                "project": {
                    "package": pkg,
                    "version": importlib.metadata.version(pkg),
                    "project": title,
                },
                "before": {
                    "question": prompt,
                    "answer": utterance,
                    "history": history,
                    "evidence": [s],
                },
                "after": {
                    "question": "结合刚返回的代码和输出，你会保留哪项判断？",
                    "answer": "我指的是那次发布，请回看当时针对它的结论。",
                    "history": [
                        f"讨论的部署为7b38，输入 {query!r}。候选人主张「{quoted}」，面试官当时标记为 {v}。"
                    ],
                    "evidence": [{**s, "excerpt": src.split("部署记录 7b38")[0]}, r],
                },
            }
            cases.append(
                (
                    frozen,
                    {
                        "id": uid,
                        "quote": quoted if action != "wait" else "",
                        "alternative": opposite,
                        "action": action,
                        "change": relation,
                        "receipt_id": rid,
                        "prior": v,
                        "prior_quote": quoted,
                        "test": tested,
                        "output": func(tested),
                    },
                )
            )
    random.Random(834).shuffle(cases)
    manifest = {}
    for i, name in enumerate(("inputs", "gold")):
        path = out / f"holdout-{name}.jsonl"
        path.write_text(
            "".join(json.dumps(c[i], ensure_ascii=False) + "\n" for c in cases),
            encoding="utf8",
        )
        manifest[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    write(p.parse_args().out)
