"""错位清单里的地方，在面试里再问一次。

问法只给条件、问结果。判断来自模型听到的话，不是执行出来的，所以说对了不算再验通过。
"""

from __future__ import annotations

from proofpilot.domain import gaps

# 不含project（源码推演）：那个环节屏幕上固定摆着另一段题面代码，插进去会让人对着别的代码回答。
CODE_STAGES = ("knowledge", "design", "industry")
TELL_STAGES = ("intro", "resume")
# 只给模型和后端看的字段不进这里：开场前的页面只写“当时你以为”。
PER_MINUTES, CAP = 5, 3


def cap(minutes: int) -> int:
    return min(CAP, max(1, minutes // PER_MINUTES))


def plain(text: str) -> str:
    return (text or "").replace("`", "").strip()


def conditions(row: gaps.Gap) -> list[str]:
    first = (row.evidence or [{}])[0]
    when = first.get("when") if isinstance(first, dict) else None
    return [plain(c).rstrip("。") for c in when or () if isinstance(c, str) and plain(c)][:3]


def title_of(row: gaps.Gap) -> str:
    return plain((row.source or {}).get("title", "")) or "你的项目"


def question_for(row: gaps.Gap) -> str:
    """问不出来就返回空串，例如没有记下当时的情形。题面里不能出现正确结果或上次的说法。"""
    if row.kind == "retell":
        line = f"换个话题。讲讲「{title_of(row)}」里的一处处理：当时遇到什么情况，你具体怎么做，为什么这么做？"
    else:
        when = conditions(row)
        if not when:
            return ""
        line = f"回到「{title_of(row)}」。如果{'，并且'.join(when)}，你这个函数接下来会做什么？"
    hidden = [plain(row.actual), plain(row.thought)]
    return "" if any(len(text) >= 4 and text in line for text in hidden) else line


def candidates(rows: list[gaps.Gap], minutes: int) -> list[gaps.Gap]:
    """到期的优先，其次是面试里还没说对过的、反复出现的。同一句问法只问一次。"""
    live = [r for r in rows if r.state in {"open", "practising"} and question_for(r)]
    live.sort(key=lambda r: (not gaps.is_due(r), any(h.get("event") == "interview_right" for h in r.history or ()), -r.seen))
    chosen: dict[str, gaps.Gap] = {}
    for row in live:
        chosen.setdefault(question_for(row), row)
    return list(chosen.values())[: cap(minutes)]


def stages_for(kind: str, planned: list[str]) -> list[str]:
    """代码类放技术环节，一个技术环节都没有时才放到经历追问里。"""
    if kind == "retell":
        return [s for s in planned if s in TELL_STAGES]
    return [s for s in planned if s in CODE_STAGES] or [s for s in planned if s == "resume"]


def brief(row: gaps.Gap) -> dict:
    """开场前给本人看的一条。转述类记的是想让人记住的话，提前写出来就等于给了稿子，只写在哪段经历里。"""
    return {
        "gap_id": row.id, "kind": row.kind, "title": title_of(row),
        "thought": "" if row.kind == "retell" else plain(row.thought),
        "stages": list(TELL_STAGES) if row.kind == "retell" else [*CODE_STAGES, "resume"],
    }


JUDGE = """判断候选人这次的回答和实际结果的关系。
right：他说的做法和“实际”一致。
wrong：他说的和“上次他以为的”一样，或者同样与“实际”相反。
unclear：没说清、只说了一部分、说不知道、答的是别的事。拿不准一律选unclear。
quote必须从他的回答里原样抄一段最能支持你判断的话，不改一个字。"""


def facts_for(row: gaps.Gap, question: str) -> str:
    goal = "他想让面试官记住、上次没传到的事" if row.kind == "retell" else "实际"
    lines = [f"问题：{question}", f"{goal}：{plain(row.thought if row.kind == 'retell' else row.actual)}"]
    if row.kind != "retell":
        lines.append(f"上次他以为的：{plain(row.thought)}")
    else:
        lines.append("这一题只判两种：这次讲到了选right，没讲到或只沾边选unclear，说得与那件事相反选wrong。")
    return "\n".join(lines)
