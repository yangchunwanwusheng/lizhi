from proofpilot.domain import roles
from proofpilot.domain.challenges import TASKS, catalog
from proofpilot.domain.policy import _rank_tasks
from proofpilot.domain.portfolio import attempt_observations
from proofpilot.domain.practice_matching import _training_index, feedback_practice_topics

PYTHON = "agent-python-job-processing"
SQL = "agent-idempotency-recovery"
TRAIN = "agent-python-idempotent-deliveries"


def attempt(task_id):
    """构造完成提交时保留的公开成绩快照。"""
    task = TASKS[task_id]
    data = {key: task[key] for key in ("skill", "family_id", "phase", "split", "grade_version", "hint_level", "independent_retest")}
    data.update(task_id=task_id, status="correct", passed=True, assisted=False)
    return {"id": task_id, "kind": "attempt", "data": data, "created_at": "2026-11-24T00:00:00Z"}


def candidates(records):
    """按实际推荐入口回放题族候选。"""
    return _rank_tasks(records, [], {"remaining": {"minutes": 40, "executions": 5}}, [], role_id="agent-app-dev", profile_revision=roles.PROFILE_REVISION)[0]


def test_separate_sql_and_python_training_and_retest_evidence():
    """SQL完成后Python仍可训练，Python训练后优先推荐Python复测，反向亦然。"""
    sql_ids = ["agent-idem-recovery-train"] + [f"agent-idem-recovery-retest-{i}" for i in range(1, 6)]
    after_sql = candidates([attempt(task_id) for task_id in sql_ids])
    assert any(item["family_id"] == PYTHON and item["task_id"] == TRAIN for item in after_sql)
    assert not any(item["family_id"] == SQL for item in after_sql)
    after_python = candidates([attempt(TRAIN)])
    selected = next(item for item in after_python if item["family_id"] == PYTHON)
    assert selected["action"] == "retest" and TASKS[selected["task_id"]]["kind"] == "python"
    assert any(item["family_id"] == SQL and item["task_id"] == sql_ids[0] for item in after_python)
    assert all(row["family_id"] == SQL for row in attempt_observations([attempt(x) for x in sql_ids]))


def test_python_delivery_task_keeps_prior_agent_missions_unchanged():
    """新题可见且不暴露服务端测试，旧任务仍使用旧题池。"""
    task = TASKS[TRAIN]
    old = roles.task_families("agent-app-dev", "2026-11-19.2")
    current = roles.task_families("agent-app-dev", roles.PROFILE_REVISION)
    assert not roles.task_in_scope(task, "agent-app-dev", old, "2026-11-19.2")
    assert roles.task_in_scope(task, "agent-app-dev", current, roles.PROFILE_REVISION)
    public = next(item for item in catalog("agent-app-dev") if item["id"] == TRAIN)
    assert public["kind"] == "python" and public["starter"] and "tests" not in public
    retests = [item for item in TASKS.values() if item["family_id"] == PYTHON and item["independent_retest"]]
    assert len(retests) == 5 and all(item["kind"] == "python" for item in retests)


def test_feedback_matching_indexes_only_the_pinned_role_snapshot():
    """新增题不进入旧索引，也不改变旧岗位的TF-IDF权重或反馈候选。"""
    from sklearn.feature_extraction.text import TfidfVectorizer

    revision = "2026-11-19.2"
    ids, vectorizer, matrix = _training_index("agent-app-dev", revision)
    expected_ids = sorted(key for key, task in TASKS.items() if task.get("split") == "train" and "agent-app-dev" in task.get("role_ids", []) and task["family_id"] in roles.task_families("agent-app-dev", revision))
    assert ids == expected_ids and TRAIN not in ids
    texts = [" ".join(TASKS[key][field] for field in ("title", "skill", "prompt")) for key in ids]
    baseline = TfidfVectorizer(analyzer="char", ngram_range=(2, 3)).fit_transform(texts)
    assert (matrix != baseline).nnz == 0
    assert TRAIN in _training_index("agent-app-dev", roles.PROFILE_REVISION)[0]
    assert not _training_index("agent-app-dev", "2026-11-04.1")[0]
    records = [
        {"id": "a", "kind": "answer", "data": {"question_id": "q"}},
        {"id": "f", "kind": "assessment", "data": {"target_id": "a", "gaps": [TASKS[TRAIN]["prompt"]]}},
    ]
    _, old_options = feedback_practice_topics(records, "agent-app-dev", revision)
    _, new_options = feedback_practice_topics(records, "agent-app-dev", roles.PROFILE_REVISION)
    assert TRAIN not in old_options and TRAIN in new_options


def test_hints_and_observations_do_not_cross_measurement_families():
    """SQL提示不能污染Python复测，Python提示也不能污染SQL复测。"""
    python_retest = "agent-python-job-retest-refund"
    sql_retest = "agent-idem-recovery-retest-1"

    def hint(task_id):
        return {"id": "hint-" + task_id, "kind": "hint", "data": {"task_id": task_id}, "created_at": "2026-11-23T00:00:00Z"}

    observations = attempt_observations([hint("agent-idem-recovery-train"), attempt(python_retest)])
    assert observations[-1]["basis"] == "explicit"
    observations = attempt_observations([hint(TRAIN), attempt(sql_retest)])
    assert observations[-1]["basis"] == "explicit"
    assert all("tests" not in item for item in catalog("agent-app-dev") if item["family_id"] == PYTHON)
