"""按有效事件还原本环节的议程。已问过不等于用户已掌握。"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from proofpilot.domain import tempo
from proofpilot.domain.interview_topics import TOPICS, preferred, topic_choices

POLICY_VERSION = "agenda-1"
TECHNICAL = {"knowledge", "design", "resume", "project", "industry"}
LEVELS = ("", "一个可观察的具体例子", "解释一处机制", "改变一个边界条件", "比较代价和适用范围")
# 只用于给可选角度排序，不能由岗位词推断本人能力、职责或发言意图。
HINTS = {
    "concurrency": ("并发", "互斥", "事务"),
    "contract": ("超时", "幂等", "工具调用", "接口"),
    "diagnosis": ("监控", "排障", "定位"),
    "testing": ("验证", "评测", "测试", "检索"),
    "security": ("权限", "安全", "认证"),
    "failure": ("恢复", "可靠", "降级", "容错"),
    "capacity": ("容量", "并发", "性能"),
    "validate": ("评估", "验证", "评测"),
    "rollback": ("回滚", "灰度"),
    "cost": ("成本", "预算"),
    "ownership": ("协作", "分工"),
    "outcome": ("落地", "效果", "验收"),
}


def source_without_parameters(stage):
    probe = stage.get("probe") or {}
    if probe.get("mutation_type") not in {"project_example", "source_run"}:
        return False
    try:
        fn = ast.parse(probe.get("before_code") or "").body[0]
    except (SyntaxError, IndexError, ValueError):
        return False
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    args = fn.args
    return not (args.args or args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg)


def unsupported_reference(stage, line, evidence, cited):
    """只验证声称已经给出的题面与明确代码标识，不把普通技术讨论当作源码断言。"""
    if not (stage.get("probe") or stage.get("task_summary")) and re.search(
        r"(?:题意|题面|题目|源码|代码)(?:里|中|上)?(?:已经|明确|已)?(?:写|规定|要求|给出|显示|提到)", line
    ):
        return True
    if not any(key == "src" or key.startswith("code") for key in cited):
        return False
    snippets = [item["excerpt"] for item in evidence if item["id"] in cited]
    names = re.findall(r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+|[A-Za-z][A-Za-z0-9_]*(?=\())", line)
    return any(not any(name in text for text in snippets) for name in names)


def normalized_question(value):
    """只合并不改变条件的表面变体，保留数字、否定词、运算符和代码标识。"""
    words = re.sub(r"[\s。？！，、,.?!：:]+", "", value)
    return re.sub(r"(?:呢|啊|呀|吧)+$", "", words)


def repeated(question, seen):
    return normalized_question(question) in seen | {"", "你怎么看", "怎么看", "还有吗", "说说看", "能具体点吗"}


def _ranked(stage, rows, profile, known=None):
    used = {d.get("topic") for d in (r.get("decision") or {} for r in rows)}
    pool = TOPICS.get(stage["id"], ())
    if source_without_parameters(stage):
        return [(key, msg) for key, msg in [
            ("evidence", "仅凭这个返回值，还不能判断什么？"),
            ("test", "如果函数返回值变了，怎样让测试及时发现？"),
            ("maintain", "怎样改写这个函数，同时保持返回结果不变？"),
        ] if key not in used]
    if stage["id"] == "project":
        return list(topic_choices(stage, rows, offline=True, known=known).values())
    focus = profile.get("goal", "")
    jd = profile.get("jd", "")
    asked = {normalized_question(t.get("question", "")) for t in rows}

    def priority(entry):
        hints = HINTS.get(entry[0], ())
        return sum(3 * (w in focus) + (w in jd) for w in hints)

    return [
        (code, prompt) for code, _, prompt in preferred(sorted(pool, key=priority, reverse=True), known)
        if code not in used and normalized_question(prompt) not in asked
    ]


@dataclass(frozen=True)
class Agenda:
    current: str
    depth: int
    level: int
    coverage: tuple[str, ...]
    options: tuple[tuple[str, str], ...]
    focus: str
    gear: str = tempo.STEADY

    @property
    def aim(self):
        """这一问实际用的难度。放慢降一级，加深升一级，不改本题原来的定级。"""
        return max(1, min(4, self.level + tempo.SHIFT[self.gear]))

    @property
    def next_option(self):
        return self.options[0] if self.options else None

    def constrain(self, routes, seconds):
        """保留纠正、等待、实战与转场。两次后只给能改变结论的追问留空间。"""
        if self.depth >= 3 or (self.depth >= 2 and seconds <= 45):
            keep = {"pivot"}
            if self.depth == 3 and seconds > 45:
                # 只允许一次带双引用的冲突核对，不允许用新证据重置深度。
                keep.add("reconcile")
            for key in tuple(routes):
                if key not in keep:
                    routes.pop(key)
        elif self.depth == 2:
            routes.pop("observe", None)
        tempo.constrain(self.gear, self.depth, routes)
        if self.next_option:
            routes["pivot"] += "新方向：" + self.next_option[1] + "结合本场材料提问，拒谈时避开整个原话题。"
        else:
            routes["pivot"] += "本环节预定角度已用完，优先转场或邀请用户补充，不重开已结束的缺口。"

    def guidance(self):
        labels = {k: label for k, label, _ in TOPICS[self.focus]}
        previous = "、".join(labels.get(t, "开场问题") for t in self.coverage)
        rest = "、".join(labels[t] for t, _ in self.options[:3])
        return (
            f"当前方向是{labels.get(self.current, '开场问题')}，已经追问{self.depth}次。"
            f"已收到作答的方向：{previous or '暂无'}。其他可选方向：{rest or '已讨论完'}。"
            f"这次以{LEVELS[self.aim]}为起点。回答完整才增加一个约束，"
            "仍缺基础理解时换成具体场景。本人已答清、不知、没参与或不愿谈就转向。"
            "只有能改变判断的矛盾、新证据或反例才继续。不要重复已经给出的做法。"
        )

    def decision(self, probe, signal, *, prompted_topic=None):
        target = prompted_topic or (self.next_option[0] if probe == "pivot" and self.next_option else self.current)
        level = self.aim
        if signal in {"unknown", "outside", "declined", "off_target"}:
            level = 1
        elif probe in {"counterexample", "tradeoff"}:
            level = min(4, level + 1)
        elif probe in {"repair", "restore"}:
            level = max(1, level - 1)
        switched = target != self.current
        reason = "沿本次回答核实一个新条件"
        if switched:
            reason = "已讨论当前方向，改问尚未涉及的内容"
            if self.depth >= 3:
                reason = "当前方向已连续深入，留出时间考察其他要求"
            elif signal in {"outside", "declined", "unknown"}:
                reason = "尊重本人说明的经历边界"
        return dict(
            policy_version=POLICY_VERSION,
            asked_target=self.current, next_target=target, depth=self.depth,
            target_label=next((name for k, name, _ in TOPICS[self.focus] if k == target), "当前问题"),
            remaining_targets=[code for code, _ in self.options if code != target],
            difficulty=level, **({"eased": self.aim - self.level} if self.aim != self.level else {}), reason=reason,
            covered_targets=list(dict.fromkeys((*self.coverage, self.current))),
            **({"topic": target} if switched else {}),
        )


def restore(stage, rows, profile, project_id=None, *, known=None, gear=tempo.STEADY):
    """状态由当前会话有效历史重建。问题所属方向和下一题的目的分别保存。"""
    local = []
    current, depth = "opening", 0
    base = {"basic": 1, "advanced": 3}.get(profile.get("difficulty"), 2)
    if known is not None and known.value("level") in (1, 2, 3):
        base = known.value("level")  # 本人从几级起步更顺，学到了就从那里开始
    level = base
    coverage = {}
    for row in rows:
        if row.get("stage_id") != stage["id"]:
            continue
        d = row.get("decision") or {}
        if d.get("project_id") != project_id or d.get("intent") in {"wait", "rephrase"}:
            continue
        local.append(row)
        if row.get("control") and d.get("intent") != "pivot":
            continue
        if not row.get("control") and (row.get("answer") or "").strip():
            coverage[d.get("asked_target", current)] = None
        after = d.get("next_target") or d.get("topic")
        if after and after != current:
            current, depth, level = after, 0, _plain(d, base)
        elif d.get("probe") and d.get("probe") != "pivot":
            depth += 1
            level = _plain(d, level)
    return Agenda(current, depth, level, tuple(coverage), tuple(_ranked(stage, local, profile, known)), stage["id"], gear)


def _plain(decision, fallback):
    """去掉当时放慢或加深的那一级，免得越调越偏。"""
    level = decision.get("difficulty")
    return max(1, min(4, level - decision.get("eased", 0))) if level else fallback
