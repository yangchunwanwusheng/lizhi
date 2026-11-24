"""从已发布训练题的公开题面中，找出可供用户核对的练习选项。"""

import re
from functools import lru_cache

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.contracts import assessment_text_items, latest_undisputed_answers
from proofpilot.domain.portfolio import SCORED_OUTCOMES, classify_attempt
from proofpilot.domain import roles

# 只匹配已发布训练题实际考查的主题。命中只供选择练习，不进入能力判定。
PRACTICE_TOPICS = {
    "agent-tool-authorization": re.compile(r"工具调用|工具授权|工具权限|(?<![a-z])(?:tool|function) calling(?![a-z])"),
    "agent-rag-evidence": re.compile(r"检索过滤|检索引用|引用来源|检索增强|向量检索|(?<![a-z])rag(?![a-z])"),
    "agent-idempotency-recovery": re.compile(r"幂等|重复投递|重复副作用|(?<![a-z])idempoten(?:cy|t)(?![a-z])"),
    "agent-eval-metrics": re.compile(r"评测分母|评测指标|评估指标|指标分母|(?<![a-z])(?:macro-f1|evaluation metrics?)(?![a-z])"),
}


@lru_cache(maxsize=16)
def _training_index(role_id: str, revision: str | None):
    """索引只包含Agent训练题的名称、技能与题面，不接触复测题或判分依据。"""
    from sklearn.feature_extraction.text import TfidfVectorizer

    families = roles.task_families(role_id, revision)
    documents = sorted(
        (key, " ".join(task[field] for field in ("title", "skill", "prompt")))
        for key, task in TASKS.items()
        if role_id in task.get("role_ids", []) and task.get("split") == "train"
        and roles.task_in_scope(task, role_id, families, revision)
    )
    if not documents:
        return [], None, None
    vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 3))
    matrix = vectorizer.fit_transform([text for _, text in documents])
    return [key for key, _ in documents], vectorizer, matrix


def related_training_ids(gaps: list[str], role_id: str, revision: str | None) -> list[str]:
    """返回文字有重合的前两道训练题。相似度仅用于显示选项，不代表诊断。"""
    if not gaps:
        return []
    ids, vectorizer, matrix = _training_index(role_id, revision)
    if not ids:
        return []
    scores = (matrix @ vectorizer.transform([" ".join(gaps)]).T).toarray().ravel()
    ranked = sorted(zip(ids, scores, strict=True), key=lambda pair: (-pair[1], pair[0]))
    return [key for key, score in ranked[:2] if score > 0]


def feedback_practice_topics(records: list[dict], role_id: str, revision: str | None) -> tuple[dict[str, list[str]], dict[str, dict[str, int]]]:
    """按时间倒序找出能对应到单一训练主题的待练反馈，保留原始评估记录以供回看。"""
    answers = {
        record["id"]
        for record in latest_undisputed_answers(records)
        if record.get("id") and not record["data"].get("feedback_hidden") and record["data"].get("mode") != "practice"
    }
    matched: dict[str, list[str]] = {}
    options: dict[str, dict[str, int]] = {}
    practiced: set[str] = set()
    reviewed_answers: set[str] = set()
    for record in reversed(records):
        data = record["data"]
        if data.get("feedback_hidden") or data.get("mode") == "practice":
            continue
        if record["kind"] == "attempt" and classify_attempt(record)["outcome"] in SCORED_OUTCOMES:
            task = TASKS.get(data.get("task_id"))
            if task:
                practiced.add(task["family_id"])
        if record["kind"] != "assessment" or not record.get("id"):
            continue
        target = data.get("target_id")
        if target not in answers or target in reviewed_answers:
            continue
        reviewed_answers.add(target)
        gaps = assessment_text_items(data.get("gaps"))
        wording = " ".join(gaps).casefold()
        topics = [family for family, pattern in PRACTICE_TOPICS.items() if pattern.search(wording)]
        for rank, task_id in enumerate(related_training_ids(gaps, role_id, revision)):
            if TASKS[task_id]["family_id"] not in practiced:
                options.setdefault(task_id, {})[record["id"]] = rank
        if len(topics) == 1 and topics[0] not in practiced:
            matched.setdefault(topics[0], []).append(record["id"])
    return matched, options
