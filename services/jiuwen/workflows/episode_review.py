"""复盘片段使用后端分配的行号。题面和自述里的编号不参与授权。"""

import json
import re

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class AnswerRow(BaseModel):
    """一条原答，超长时从第二片起附加片号。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    ref: str = Field(pattern=r"^t[1-9][0-9]*(p[1-9][0-9]*)?$")
    stage: str = Field(min_length=1)
    q: str = Field(min_length=1)
    a: str = Field(min_length=1)
    standalone: bool = False


class RunRow(BaseModel):
    """实际运行记录只能补充对应原答，不能单独变成一条回答。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    for_ref: str
    question: str | None = None
    verdict: str | None = None
    execution: str | None = None
    passed_count: int | None = None
    total_count: int | None = None
    hinted: bool | None = None


_ANSWERS = TypeAdapter(list[AnswerRow])
_RUNS = TypeAdapter(list[RunRow])


def episode_sources(evidence: list[dict], standalone: list[str]) -> dict[str, str]:
    """建立行号到授权块的唯一映射，校验续片和回执归属。"""

    sources = {}
    runs = set()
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
                    or (row.stage, row.q, row.standalone)
                    != (previous.stage, previous.q, previous.standalone)
                ):
                    raise ValueError("原答续片必须按序紧接同一题")
            if row.standalone:
                standalone.append(row.ref)
            sources[row.ref] = item["id"]
            previous = row
    if not sources:
        raise ValueError("复盘需要至少一条有效原答")
    return sources


def _unique_keys(pairs):
    """防止同一个JSON对象用重名键替换行号或正文。"""

    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("复盘材料行不能重复字段")
    return obj


def original_ref(key: str) -> str:
    """模型可选的是段号。只向业务端返回它所属的原始行号，保留原答续片号。"""
    return key.partition("s")[0]


def turn_number(key: str) -> int:
    return int(original_ref(key)[1:].partition("p")[0])


def _parts(text: str) -> list[str]:
    """只在句末和段落分隔符切开。连续短句合并，保留否定、数字和原有标点。"""
    pieces = []
    left = 0
    for end in re.finditer(r"[。！？!?]+[」”’）]*|\.(?=\s)|[\r\n]+", text):
        if end.end() - left >= 25 and len(text) - end.end() >= 10:
            pieces.append(text[left:end.end()])
            left = end.end()
    pieces.append(text[left:])
    return pieces


def index_passages(evidence: list[dict], isolated: list[str]):
    """只在经过原始行号、分片和回执验证后调用。模型只选位置，不负责回写原话。"""
    blocks, quotes, standalone, material = {}, {}, [], []
    for item in evidence:
        if item.get("source_type") != "self_declared":
            material.append(item)
            continue
        rows = json.loads(item["excerpt"])
        changed = False
        for row in rows:
            ref = row["ref"]
            if not row["a"].strip():
                raise ValueError("复盘原答不能为空白")
            parts = _parts(row["a"])
            numbered = {}
            for i, phrase in enumerate(parts, 1):
                key = ref if len(parts) == 1 else f"{ref}s{i}"
                numbered[key] = phrase
                blocks[key] = item["id"]
                # 仅保留定位所需的连续前缀。业务端凭原答边界扩回整句。
                quotes[key] = phrase.strip()[:180]
                if ref in isolated:
                    standalone.append(key)
            if len(parts) > 1:
                row["a"] = numbered
                changed = True
        material.append(
            {**item, "excerpt": json.dumps(rows, ensure_ascii=False, separators=(",", ":"))} if changed else item
        )
    return blocks, quotes, standalone, material


def review_choices(refs: list[str]) -> list[str]:
    """前移只允许后续回答。比较两种说法时，任一原答都可作为起点。"""

    first = turn_number(refs[0]) if refs else None
    choices = ["retain", "clarify", "boundary", "correct"]
    if any(turn_number(ref) != first for ref in refs):
        choices.extend(f"advance:{ref}" for ref in refs if turn_number(ref) != first)
        choices.extend(f"distinguish:{ref}" for ref in refs)
    return choices
