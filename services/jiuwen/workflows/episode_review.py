"""复盘片段使用后端分配的行号。题面和自述里的编号不参与授权。"""

import json
import re
from collections import defaultdict
from itertools import product, zip_longest
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class AnswerRow(BaseModel):
    """一条原答，超长时从第二片起附加片号。

    同一道原题答过几次时，行号后面带v加次序；c开头的是他在别的题上说的话，只供核对，不评。
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    ref: str = Field(pattern=r"^(t[1-9][0-9]*(v[1-9][0-9]*)?|c[1-9][0-9]*)(p[1-9][0-9]*)?$")
    stage: str = Field(min_length=1)
    q: str = Field(min_length=1)
    a: str = Field(min_length=1)
    standalone: bool = False
    revised: bool = False
    asked: str | None = None  # 当时把原题换小之后的问法，q始终是原题
    hint: int | None = Field(default=None, ge=1, le=3)  # 作答之前已经给到第几级提示
    prior: list[str] = Field(default_factory=list, max_length=11)


class RunRow(BaseModel):
    """实际运行记录只能补充对应原答，不能单独变成一条回答。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    for_ref: str
    question: str | None = None
    verdict: str | None = None
    execution: str | None = None
    prediction: Literal["pass", "fail"] | None = None
    matches_prediction: bool | None = None
    passed_count: int | None = None
    total_count: int | None = None
    hinted: bool | None = None


_ANSWERS = TypeAdapter(list[AnswerRow])
_RUNS = TypeAdapter(list[RunRow])


def episode_sources(evidence: list[dict], revised: set[str] | None = None) -> list[tuple[str, str]]:
    """核对行、续片和回执，只接受两条不同有效原答间的显式授权。"""

    sources = {}
    runs = set()
    isolated = set()
    edges = []
    previous = None
    for item in evidence:
        rows = json.loads(item["excerpt"], object_pairs_hook=_unique_keys)
        if not rows:
            raise ValueError("复盘材料块不能为空")
        if item.get("source_type") == "workbench_run":
            for run in _RUNS.validate_python(rows):
                if (
                    run.for_ref in runs
                    or run.for_ref not in sources
                    or "p" in run.for_ref
                ):
                    raise ValueError("运行回执只能对应一条已提供的原答")
                runs.add(run.for_ref)
            continue
        if item.get("source_type") != "self_declared":
            raise ValueError("复盘只接受原答和对应的执行回执")
        for row in _ANSWERS.validate_python(rows):
            if row.ref in sources:
                raise ValueError("复盘原答的行号不能重复")
            base, _, part = row.ref.partition("p")
            if part:
                number = int(part)
                prior = base if number == 2 else f"{base}p{number - 1}"
                if (
                    previous is None
                    or previous.ref != prior
                    or row.prior
                    or (row.stage, row.q, row.standalone, row.revised, row.asked, row.hint)
                    != (previous.stage, previous.q, previous.standalone, previous.revised, previous.asked, previous.hint)
                ):
                    raise ValueError("原答续片必须按序紧接同一题")
            elif previous and _place(base) <= _place(previous.ref):
                raise ValueError("复盘原答必须按面试顺序提供")
            if row.standalone or row.revised:
                isolated.add(base)
            if revised is not None and row.revised:
                revised.add(row.ref)
            if len(row.prior) != len(set(row.prior)) or any(key not in sources or "p" in key for key in row.prior):
                raise ValueError("关联来源必须是前面已提供的不同原题，不能引用续片")
            edges.extend((key, base) for key in row.prior)
            sources[row.ref] = item["id"]
            previous = row
    if not sources:
        raise ValueError("复盘需要至少一条有效原答")
    if any(a in isolated or b in isolated or a in runs or b in runs for a, b in edges):
        raise ValueError("独立题、更正和运行回执不能与其他问答关联")
    return edges


def _unique_keys(pairs):
    """防止同一个JSON对象用重名键替换行号或正文。"""

    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("复盘材料行不能重复字段")
    return obj


def original_ref(key: str) -> str:
    """模型可选的是段号。只向业务端返回它所属的原始行号，保留原答续片号。"""
    return key.partition("s")[0]


def answer_ref(key: str) -> str:
    """去掉分段和续片号，回到它所属的那条原答。"""
    return original_ref(key).partition("p")[0]


def question_ref(key: str) -> str:
    """同一道原题的几次回答归到一处。"""
    return answer_ref(key).partition("v")[0]


def graded(key: str) -> bool:
    """只有本题的回答可以评，别处说过的话只供核对。"""
    return key.startswith("t")


def turn_number(key: str) -> int:
    """问次标识不受分段和跨块续片影响。"""
    return _place(key)[0]


def _place(key: str) -> tuple[int, int]:
    """题次和同题第几次，不受分段和跨块续片影响。"""
    number, _, again = answer_ref(key)[1:].partition("v")
    return int(number), int(again or 0)


# 半角问号和叹号只有贴着话尾才算句末：“where id=? and”这类代码里的不能把一句话劈开。
_SENTENCE_END = r"[。！？]+[」”’）]*|(?<=[^\s=<>!?&|(,.])[!?]+[」”’）\"']*(?=\s|$|[一-龥])|\.(?=\s)|[\r\n]+"


def _parts(text: str) -> list[str]:
    """短答保留完整语境。长答按连续整句定位，避免将分工、否定和条件单独切出。"""
    if len(text) <= 150:
        return [text]
    pieces = []
    left = 0
    for end in re.finditer(_SENTENCE_END, text):
        if end.end() - left >= 100 and len(text) - end.end() >= 25:
            pieces.append(text[left:end.end()])
            left = end.end()
    pieces.append(text[left:])
    return pieces


def index_passages(evidence: list[dict], offsets: dict[str, int] | None = None):
    """只在经过原始行号、分片和回执验证后调用。模型只选位置，不负责回写原话。"""
    blocks, quotes, material = {}, {}, []
    consumed = defaultdict(int)
    for item in evidence:
        if item.get("source_type") != "self_declared":
            material.append(item)
            continue
        rows = json.loads(item["excerpt"])
        changed = False
        for row in rows:
            ref = row["ref"]
            if "prior" in row:
                del row["prior"]
                changed = True
            if not row["a"].strip():
                raise ValueError("复盘原答不能为空白")
            parts = _parts(row["a"])
            numbered = {}
            for i, phrase in enumerate(parts, 1):
                key = ref if len(parts) == 1 else f"{ref}s{i}"
                numbered[key] = phrase
                blocks[key] = item["id"]
                # 引文来自已读原答，并非模型复写。完整保留段尾，尤其是紧接前句的否定或更正。
                quotes[key] = phrase.strip()
                # 偏移以用户原答的Unicode码点计数，续片沿用同一计数器。不能用首个字面命中替代选择。
                turn = answer_ref(key)
                if offsets is not None:
                    offsets[key] = consumed[turn] + len(phrase) - len(phrase.lstrip())
                consumed[turn] += len(phrase)
            if len(parts) > 1:
                row["a"] = numbered
                changed = True
        material.append(
            {**item, "excerpt": json.dumps(rows, ensure_ascii=False, separators=(",", ":"))} if changed else item
        )
    return blocks, quotes, material


def review_choices(refs: list[str], edges: list[tuple[str, str]], revised: set[str] | None = None) -> list[str]:
    """一次选定动作和原文位置。每条获准的题间关系先分配一个位置，再轮流分配其余段落组合。"""

    by_turn = defaultdict(list)
    for ref in refs:
        by_turn[ref.partition("p")[0].partition("s")[0]].append(ref)
    choices = [f"{ref}:{kind}" for ref in refs for kind in ("retain", "clarify", "boundary")]
    # 单答更正只能来自显式修订的记录。口头改口要同时指出原答和获准关联的更正。
    choices.extend(f"{ref}:correct" for ref in refs if revised and original_ref(ref) in revised)
    pairs = [product(by_turn[a], by_turn[b]) for a, b in edges]
    remaining = max(150, len(pairs))
    for batch in zip_longest(*pairs):
        for pair in batch:
            if pair is None:
                continue
            a, b = pair
            choices.extend(f"{a}>{b}:{kind}" for kind in ("advance", "distinguish", "amend"))
            remaining -= 1
            if not remaining:
                return choices
    return choices
