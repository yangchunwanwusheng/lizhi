"""G1 项目目录：每道题都能回答"问的是哪个项目、依据什么"。

合成材料，不含真实资料。甲=订单台（前端提交），乙=报表助手（调度），两项目同名 dispatch。
对应 07 的 A01–A08。固定输出替身只验证系统装箱，不验证模型自然度。
"""

import json

import pytest

from proofpilot.domain import interview_catalog as ic
from proofpilot.domain import live_dialogue as live

SID = "s" * 32
JIA, YI = "订单台", "报表助手"
JIA_DUTY = "我负责订单提交页面，只在请求里带请求编号，不做结果校验。"
YI_DUTY = "我负责报表调度，dispatch 之后会校验结果文件是否生成。"
JIA_CODE = 'def dispatch(order):\n    return {"request_id": order.request_id}'
FILLER = "负责智能体工具调用与异常恢复。"
TAIL_EVAL = "需要独立搭建检索评测集并解释召回失败的原因。"
TAIL_ORDER = "需要保障订单提交超时后的状态一致性。"
QUESTION = "订单提交超时后，你会让用户直接重试吗？"
ANSWER = "超时了一定会回滚。"


def jd_with_tail(position: int, tail: str) -> str:
    """构造总长确定、尾句恰好从第 position 字（0 起）开始的岗位说明；尾句前一句以句号结束。"""
    assert position >= 10
    prefix = (FILLER * (position // len(FILLER) + 1))[: position - 1] + "。"
    jd = prefix + tail
    assert len(prefix) == position and jd.index(tail) == position and len(jd) <= 1200
    return jd


def projects(*, with_empty_first=False, twin=False):
    rows = []
    if with_empty_first:
        rows.append({"name": "未说明职责的项目", "contribution": "", "stack": "", "result": "", "quote": ""})
    rows += [
        {
            "name": JIA,
            "contribution": JIA_DUTY,
            "stack": "Vue / FastAPI",
            "result": "提交成功率提升",
            "quote": JIA_DUTY,
        },
        {"name": YI, "contribution": YI_DUTY, "stack": "Python / ARQ", "result": "报表按时生成", "quote": YI_DUTY},
    ]
    if twin:
        rows.append({**rows[-1], "stack": "Go / Temporal", "result": "另一仓库的报表调度"})
    return rows


def make_plan(
    *,
    items=None,
    jd=None,
    origin="repository",
    code=None,
    claims=None,
    stage_id="design",
    stage_project=None,
    priority="",
    sources=None,
):
    items = items if items is not None else projects()
    first = items[0] if items else {"contribution": ""}
    stage = {"id": stage_id, "title": "系统设计", "minutes": 8, "host": "技术负责人"}
    if stage_project is not None:
        stage["project_id"] = stage_project
    return {
        "session_id": SID,
        "profile": {
            "role": "AI应用开发工程师",
            "company": "星海科技（示例）",
            "jd": jd if jd is not None else jd_with_tail(700, TAIL_ORDER),
            "goal": "",
            "priority": priority,
            "difficulty": "adaptive",
            "experience": "campus",
            "contribution": first["contribution"],
        },
        "material": {
            "claim": first["contribution"],
            "origin": origin,
            "commit": "c0ffee1234",
            "repository": "repo-jia",
            "code_evidence": code
            if code is not None
            else [{"path": "src/order/dispatch.py", "line": 42, "excerpt": JIA_CODE}],
            "code_audits": [
                {
                    "claim": claim,
                    "evidence": (
                        code
                        if code is not None
                        else [{"path": "src/order/dispatch.py", "line": 42, "excerpt": JIA_CODE}]
                    ),
                }
                for claim in (claims if claims is not None else [first["contribution"]])
            ],
            "dossier": {
                "projects": items,
                "priority": priority,
                "exclusions": "",
                "company_context": "企业背景标记，来自公开介绍",
                "sources": sources or [],
            },
            "dossier_id": "d" * 32,
            "scan_id": "scan",
        },
        "stages": [stage],
    }


def facts(plan, stage_id=None, answer=ANSWER, turns=(), question=QUESTION):
    stage = {**plan["stages"][0], "id": stage_id or plan["stages"][0]["id"]}
    return {
        item["id"]: item
        for item in live._facts(plan, stage, None, answer, None, turns=turns, session_id=SID, question=question)
    }


def cv_data(items):
    return json.loads(items["cv"]["excerpt"])


def job_data(items):
    return json.loads(items["job"]["excerpt"])


def jd_of(items):
    return job_data(items).get("JD", "")


def code_text(items):
    return json.loads(items["code"]["excerpt"])["实现"]


def bound(plan, index=0):
    """把唯一环节绑到第 index 个项目，模拟开场时的服务端绑定。"""
    catalog = ic.catalog_for(plan)
    return {**plan, "stages": [{**plan["stages"][0], "project_id": catalog.projects[index].project_id}]}


# ================================================================== A01 同题同答仅换目标项目
def test_a01_switch_target_with_identical_material_changes_references():
    """同一份固定材料（证据跟着主张绑到甲），只改环节绑定：目标换到乙后分工换成乙，甲的代码不再送出。"""
    plan = make_plan()
    catalog = ic.catalog_for(plan)
    jia = catalog.projects[0].project_id
    assert catalog.first_with_code.project_id == jia and not catalog.projects[1].code
    at_jia = facts(bound(plan, 0))
    at_yi = facts(bound(plan, 1))
    assert cv_data(at_jia)["本题项目"]["名称"] == JIA
    assert cv_data(at_jia)["本题项目"]["本人陈述的分工"] == JIA_DUTY
    assert cv_data(at_yi)["本题项目"]["名称"] == YI
    assert cv_data(at_yi)["本题项目"]["本人陈述的分工"] == YI_DUTY
    assert "code" in at_jia and code_text(at_jia) == JIA_CODE
    assert "src/order/dispatch.py:42" in at_jia["code"]["path"]
    assert "code" not in at_yi, "乙没有绑定代码，不能把甲的实现带给乙"
    assert JIA_CODE not in json.dumps(at_yi, ensure_ascii=False)
    # 反向材料：主张来自乙的分工，证据应绑到乙
    plan_yi = make_plan(claims=[YI_DUTY])
    other = ic.catalog_for(plan_yi)
    assert other.first_with_code.project_id == other.projects[1].project_id
    at_yi2 = facts(bound(plan_yi, 1))
    assert "code" in at_yi2 and code_text(at_yi2) == JIA_CODE


def test_a01_runtime_switch_uses_same_material():
    """本人当场说"我指的是报表助手"后，下一题目录以乙为目标，同一份材料不变。"""
    plan = make_plan()
    yi = ic.catalog_for(plan).projects[1].project_id
    turns = [
        {
            "turn_id": "t",
            "session_id": SID,
            "stage_id": "design",
            "question": QUESTION,
            "answer": "我指的是报表助手",
            "decision": {"intent": "ask", "project_switch": {"project_id": yi}},
        }
    ]
    data = cv_data(facts(plan, turns=turns))
    assert data["本题项目"]["名称"] == YI and data["本题项目"]["编号"] == yi
    assert all(row["名称"] == JIA for row in data["其他项目"])


# ================================================================== A02 身份、版本与职责修订分开
def test_a02_identity_ignores_code_version_but_binding_records_it():
    """项目身份不含代码版本；同一项目换提交后编号不变，版本记在代码引用上。"""
    a = ic.build(make_plan()["material"], make_plan()["profile"])
    b = ic.build({**make_plan()["material"], "commit": "deadbeef99"}, make_plan()["profile"])
    assert [p.project_id for p in a.projects] == [p.project_id for p in b.projects]
    assert a.projects[0].version == "c0ffee1234" and b.projects[0].version == "deadbeef99"


def test_a02_same_name_different_duty_or_stack_are_distinct_and_both_kept():
    """同名项目：职责不同、或职责相同但技术栈与结果不同（另一个仓库），编号不同且都保留。"""
    items = [
        {"name": "调度平台", "contribution": "我负责调度", "stack": "Python", "result": "A", "quote": ""},
        {"name": "调度平台", "contribution": "我负责前端页面", "stack": "Vue", "result": "B", "quote": ""},
        {"name": "调度平台", "contribution": "我负责调度", "stack": "Go", "result": "C", "quote": ""},
    ]
    plan = make_plan(items=items)
    catalog = ic.catalog_for(plan)
    ids = [p.project_id for p in catalog.projects]
    assert len(set(ids)) == 3 and len(catalog.projects) == 3
    assert catalog.same_names
    # 目录以编号区分同名项目
    data = cv_data(facts(bound(plan, 0)))
    assert "同名" in data["说明"]
    assert len({data["本题项目"]["编号"], *(r["编号"] for r in data["其他项目"])}) == 3


def test_a02_exact_duplicates_are_never_dropped():
    """完全相同的两条记录也不能丢：用序号区分。"""
    row = {"name": "调度平台", "contribution": "我负责调度", "stack": "", "result": "", "quote": ""}
    catalog = ic.build(make_plan(items=[row, row])["material"], make_plan(items=[row, row])["profile"])
    assert len(catalog.projects) == 2 and catalog.projects[0].project_id != catalog.projects[1].project_id
    assert catalog.projects[1].project_id.endswith("-1")


def test_a02_contribution_revision_changes_identity_but_persistent_id_wins():
    """分工修订（改了一个字）得到新编号；队友给了持久 ID 时以持久 ID 为准。"""
    base = {"name": "调度平台", "contribution": "我负责调度"}
    revised = {"name": "调度平台", "contribution": "我负责调度与重试"}
    assert ic.project_id_for(base) != ic.project_id_for(revised)
    assert ic.project_id_for({**base, "id": "stable-77"}) == "p-stable-77"
    assert ic.project_id_for({**revised, "id": "stable-77"}) == "p-stable-77"


@pytest.mark.parametrize(
    ("items", "claims", "expect"),
    [
        (projects(with_empty_first=True), [JIA_DUTY], {1}),  # 空职责不作证：证据归甲而不是首项
        (projects(), [JIA_DUTY, YI_DUTY], {0, 1}),  # 两条主张各归各的项目，不是并列
        (projects(), ["没有任何项目提到过的主张内容"], set()),  # 对不上任何分工：留作未确认
        (projects(), ["我负责订单提交页面"], {0}),  # 唯一命中才绑
        ([{"name": "只有名字", "contribution": "", "stack": "", "result": "", "quote": ""}], ["只有名字"], set()),
        (projects(twin=True), [YI_DUTY], set()),  # 孪生项职责相同：一条主张命中两项，不绑
        (
            [
                {"name": "调度", "contribution": YI_DUTY, "stack": "A", "result": "", "quote": ""},
                {"name": "调度", "contribution": YI_DUTY, "stack": "B", "result": "", "quote": ""},
            ],
            [YI_DUTY],
            set(),
        ),  # 一条主张命中两项：不绑
    ],
)
def test_a02_code_follows_claim_only_when_claim_matches_one_duty(items, claims, expect):
    plan = make_plan(items=items, claims=claims)
    catalog = ic.catalog_for(plan)
    bound_to = {p.project_id for p in catalog.projects if p.code}
    assert bound_to == {catalog.projects[i].project_id for i in expect}
    for index in expect:
        assert catalog.projects[index].code[0].line == 42
    if not expect:
        assert catalog.unbound_code and catalog.has_code
        shown = cv_data(facts(bound(plan, 0)))["本题项目"]["代码"]["归属"]
        assert shown.startswith("仓库实现，归属未确认")
        assert "code" not in facts(bound(plan, 0))
    else:
        assert not catalog.unbound_code


# ================================================================== A03 第 6 个项目
def test_a03_sixth_project_reachable_as_target_and_in_directory():
    """目标放到第 6 项：本人选中后能看到完整条目；未选中时也在目录里按编号可见，未展示项目不带入。"""
    six = [
        {
            "name": f"项目{i}",
            "contribution": f"职责{i}：负责模块{i}的调用与异常处理",
            "stack": "",
            "result": "",
            "quote": "",
        }
        for i in range(1, 6)
    ]
    six.append({"name": "报表助手", "contribution": YI_DUTY, "stack": "Python", "result": "按时生成", "quote": ""})
    plan = make_plan(items=six)
    catalog = ic.catalog_for(plan)
    sixth = catalog.projects[5].project_id
    # 默认绑定仍是首项（既有行为不变）
    bound = ic.bind_stages([{"id": "resume"}], catalog)
    assert bound[0]["project_id"] == catalog.projects[0].project_id
    # 本人切到第 6 项后成为本题项目，带完整分工、结果与技术
    data = cv_data(
        facts(
            plan,
            turns=[
                {
                    "turn_id": "t",
                    "session_id": SID,
                    "stage_id": "resume",
                    "question": "q",
                    "answer": "聊聊报表助手",
                    "decision": {"intent": "ask", "project_switch": {"project_id": sixth}},
                }
            ],
        )
    )
    assert data["本题项目"]["编号"] == sixth and data["本题项目"]["名称"] == "报表助手"
    assert data["本题项目"]["本人陈述的分工"] == YI_DUTY and data["本题项目"]["已报告结果"] == "按时生成"
    # 未选中时第 6 项仍在目录中
    idle = cv_data(facts(plan))
    assert sixth in {row["编号"] for row in idle["其他项目"]}
    assert "职责6" not in json.dumps(idle, ensure_ascii=False)


def test_directory_fits_eight_full_projects():
    eight = [
        {"name": f"项目{i}", "contribution": "职责" * 400, "stack": "栈" * 250, "result": "果" * 350, "quote": ""}
        for i in range(8)
    ]
    plan = make_plan(items=eight)
    last = ic.catalog_for(plan).projects[7].project_id
    data = facts(
        plan,
        turns=[
            {
                "turn_id": "t",
                "session_id": SID,
                "stage_id": "resume",
                "question": "q",
                "answer": "x",
                "decision": {"intent": "ask", "project_switch": {"project_id": last}},
            }
        ],
    )["cv"]["excerpt"]
    assert len(data) <= 3000 and json.loads(data)["本题项目"]["名称"] == "项目7"


# ================================================================== A04 JD 后段
@pytest.mark.parametrize("position", [620, 621, 700])
def test_a04_tail_requirement_reaches_role_stages_regardless_of_position(position):
    """核心要求从第 position 字开始：岗位类环节整段下发岗位说明，后段与前段同样可达，不靠截断。"""
    jd = jd_with_tail(position, TAIL_ORDER)
    assert len(jd) > 620 and jd.index(TAIL_ORDER) == position
    for stage_id in ("knowledge", "design", "industry", "match"):
        items = facts(make_plan(jd=jd), stage_id=stage_id)
        assert jd_of(items) == jd, stage_id
        assert items["job"]["source_type"] == "job_posting"
    # 经历与读码环节保持不下发 JD 原文，只带本人选择的重点
    for stage_id in ("intro", "resume", "project"):
        assert "JD" not in job_data(facts(make_plan(jd=jd), stage_id=stage_id)), stage_id


def test_a04_priority_is_visible_in_every_stage_and_jd_only_in_role_stages():
    """主动选择的重点在所有环节可见；无重点时字段不出现。"""
    plan = make_plan(jd=jd_with_tail(700, TAIL_EVAL), priority="重点练检索评测集的搭建")
    for stage_id in ("intro", "resume", "project", "knowledge", "design"):
        job = job_data(facts(plan, stage_id=stage_id))
        assert job["选题重点，不能推断使用过"] == "重点练检索评测集的搭建"
        assert ("JD" in job) == (stage_id not in {"intro", "resume", "project"})
    plain = job_data(facts(make_plan(priority=""), stage_id="design"))
    assert "选题重点，不能推断使用过" not in plain


def test_a04_code_reading_stage_gets_no_jd_but_role_stages_do():
    """读源码的环节不下发岗位说明（要求不等于实现）；岗位类环节下发。"""
    probe = {
        "id": "project",
        "title": "源码推演",
        "minutes": 8,
        "host": "技术面试官",
        "probe": {
            "probe_id": "p",
            "path": "mod.py",
            "before_code": "def f(x):\n    return x",
            "mutation_type": "counterfactual",
        },
    }
    plan = make_plan()
    plan["stages"][0] = probe
    items = facts(plan, stage_id="project")
    assert "JD" not in job_data(items) and items["src"]["repository_role"] == "user_project"
    for stage_id in ("knowledge", "design", "industry", "match"):
        assert jd_of(facts(plan, stage_id=stage_id))


# ================================================================== A05 只换岗位
def test_a05_role_change_moves_focus_not_experience():
    """分工不变、只换岗位：岗位说明整体更换，本人经历逐字不变。"""
    tool = make_plan(jd=jd_with_tail(700, TAIL_ORDER))
    retrieval = make_plan(jd=jd_with_tail(700, TAIL_EVAL))
    a, b = facts(tool, stage_id="design"), facts(retrieval, stage_id="design")
    assert a["cv"]["excerpt"] == b["cv"]["excerpt"]
    assert TAIL_ORDER in jd_of(a) and TAIL_EVAL not in jd_of(a)
    assert TAIL_EVAL in jd_of(b) and TAIL_ORDER not in jd_of(b)
    # 经历类环节：JD 不下发，但本人选择的重点随岗位变化
    ja = job_data(
        facts(
            {
                **tool,
                "material": {**tool["material"], "dossier": {**tool["material"]["dossier"], "priority": "工具可靠性"}},
            },
            stage_id="resume",
        )
    )
    jb = job_data(
        facts(
            {
                **retrieval,
                "material": {
                    **retrieval["material"],
                    "dossier": {**retrieval["material"]["dossier"], "priority": "检索评测"},
                },
            },
            stage_id="resume",
        )
    )
    assert "JD" not in ja and "JD" not in jb
    assert ja["选题重点，不能推断使用过"] != jb["选题重点，不能推断使用过"]


# ================================================================== A06 示例不当本人
def test_a06_example_scan_never_binds_to_personal_project():
    """先内置示例、再填个人项目且无新源码：示例描述与代码都不并入本人经历，个人目录保持自述类型。"""
    plan = bound(make_plan(origin="example", claims=[JIA_DUTY]), 0)
    catalog = ic.catalog_for(plan)
    assert catalog.code == () and catalog.unbound_code and catalog.unbound_code[0].origin == "example"
    assert catalog.first_with_code is None
    items = facts(plan, stage_id="resume")
    assert items["cv"]["source_type"] == "self_declared"
    assert cv_data(items)["本题项目"]["代码归属"] == "示例，非本人项目"
    assert "code" not in items
    examples = [item for item in items.values() if item["source_type"] == "example"]
    assert examples and all("非本人" in item["path"] for item in examples)
    assert "dispatch.py" not in items["cv"]["excerpt"]


# ================================================================== A07 更正与撤回分开
def test_a07_ownership_correction_removes_code_on_next_turn():
    """本人说"后端不是我做的"（用实际绑定的编号）：下一轮不再带该项目代码，归属标签更新。"""
    plan = make_plan()
    jia = ic.catalog_for(plan).first_with_code.project_id
    assert jia == ic.catalog_for(plan).projects[0].project_id
    turns = [
        {
            "turn_id": "t1",
            "session_id": SID,
            "stage_id": "resume",
            "question": "q",
            "answer": "后端不是我做的，我只做页面",
            "decision": {"intent": "ask", "project_switch": {"project_id": jia, "ownership": "teammate"}},
        }
    ]
    after = facts(plan, turns=turns, stage_id="resume")
    assert "code" not in after
    assert cv_data(after)["本题项目"]["归属"] == "队友负责，不问本人实现"


def test_a07_retracted_turn_does_not_apply_correction_with_real_id():
    """同一更正若所在轮次已撤回：不生效，下一轮证据与没有更正时逐项相同。"""
    plan = bound(make_plan(), 0)
    jia = ic.catalog_for(plan).first_with_code.project_id
    turns = [
        {
            "turn_id": "t1",
            "session_id": SID,
            "retracted": True,
            "stage_id": "resume",
            "question": "q",
            "answer": "x",
            "decision": {"intent": "ask", "project_switch": {"project_id": jia, "ownership": "teammate"}},
        }
    ]
    after = facts(plan, turns=turns, stage_id="resume")
    assert "code" in after
    assert after == facts(plan, stage_id="resume")


def test_a07_unknown_project_id_is_ignored():
    plan = bound(make_plan(), 0)
    turns = [
        {
            "turn_id": "t1",
            "session_id": SID,
            "stage_id": "resume",
            "question": "q",
            "answer": "x",
            "decision": {
                "intent": "ask",
                "project_switch": {"project_id": "p-does-not-exist", "ownership": "teammate"},
            },
        }
    ]
    assert ic.catalog_for(plan, turns, SID).focus is None
    assert facts(plan, turns=turns, stage_id="resume") == facts(plan, stage_id="resume")


# ================================================================== A08 搜索摘要不升级为岗位原文
def test_a08_search_summaries_never_enter_posting_evidence():
    """两份有内容的检索摘要、JD 为真实岗位说明：摘要不进岗位说明证据，job_posting 只标在 job 上。"""
    summaries = [
        "某招聘聚合页摘要：星海科技AI应用岗需要熟悉RAG与评测，来源为第三方整理。",
        "某社区转载：该公司面试共三轮，看重工程落地能力。",
    ]
    jd = jd_with_tail(700, TAIL_ORDER)
    items = facts(make_plan(jd=jd, sources=summaries), stage_id="match")
    assert all(text not in items["job"]["excerpt"] for text in summaries)
    assert jd_of(items) == jd
    assert [item["id"] for item in items.values() if item["source_type"] == "job_posting"] == ["job"]


def test_a08_employer_reply_cannot_label_search_summary_as_posting():
    """末尾反问引用检索摘要：不能被标成岗位原文。"""
    from proofpilot.domain import interview_dialogue

    summary = "某聚合页声称该岗位提供住房补贴。"
    result = {
        "next_action": "answer",
        "intent": "ask_employer",
        "employer_topic": "pay",
        "employer_kind": "fact",
        "employer_quote": summary,
        "evidence_ids": ["role"],
        "next_step": "x",
        "summary": "",
        "reason": "",
        "unresolved": "",
    }
    interview_dialogue._employer_answer(result, jd_with_tail(700, TAIL_ORDER), False)
    assert result["reply_source"] != "posting"
    assert "住房补贴" not in result["next_step"]


# ================================================================== 预算与旧断言保护
def test_evidence_budget_leaves_room_for_history():
    plan = bound(make_plan(), 0)
    plan["material"]["dossier"]["exclusions"] = "不问数据库事务"
    items = facts(plan, stage_id="resume")
    assert len(items) <= 8 and {"job", "cv", "scope", "code", "reply"} <= set(items)
    assert 8 - len(items) >= 3
    assert all(len(item["excerpt"]) <= 3000 for item in items.values())


def test_return_to_stage_keeps_run_as_only_basis():
    receipt = {
        "question": "100 元不免运费",
        "hinted": False,
        "verdict": "fail",
        "passed_count": 9,
        "total_count": 10,
        "observations": [],
        "source_excerpt": "def shipping(x): return x > 100",
        "attempt_id": "a" * 32,
    }
    stage = make_plan()["stages"][0]
    items = {item["id"] for item in live._facts(make_plan(), stage, receipt, "我认为是大于等于", None)}
    assert items == {"run"}


def test_no_projects_falls_back_to_claim():
    plan = make_plan(items=[], origin="none")
    plan["material"]["code_evidence"] = []
    plan["material"]["claim"] = "口述：我做过一个订单提交页面"
    items = facts(plan)
    assert "cv" in items and plan["material"]["claim"] in items["cv"]["excerpt"]
    assert "本题项目" not in items["cv"]["excerpt"]


def test_legacy_material_with_pooled_evidence_still_binds_when_unique():
    """旧快照只带汇总摘录与主张列表：唯一命中才绑，并列不绑。"""
    plan = make_plan()
    plan["material"]["code_evidence"] = [{"path": "src/order/dispatch.py", "line": 42, "excerpt": JIA_CODE}]
    plan["material"]["code_claims"] = [JIA_DUTY]
    plan["material"].pop("code_audits")
    catalog = ic.catalog_for(plan)
    assert catalog.first_with_code.project_id == catalog.projects[0].project_id
    plan["material"]["code_claims"] = [JIA_DUTY, YI_DUTY[:10]]
    assert ic.catalog_for(plan).first_with_code is None
    assert ic.catalog_for(plan).unbound_code


def test_bind_stages_defaults():
    plan = make_plan()
    catalog = ic.catalog_for(plan)
    stages = [{"id": s} for s in ("intro", "resume", "project", "knowledge", "design", "match", "questions")]
    got = {s["id"]: s.get("project_id") for s in ic.bind_stages(stages, catalog)}
    first = catalog.projects[0].project_id
    assert got == {
        "intro": first,
        "resume": first,
        "project": first,
        "knowledge": None,
        "design": first,
        "match": None,
        "questions": None,
    }
    example = ic.catalog_for(make_plan(origin="example", claims=[JIA_DUTY]))
    assert ic.bind_stages([{"id": "project"}], example)[0]["project_id"] is None
    # 本人显式点选优先于默认绑定
    picked = ic.bind_stages([{"id": "knowledge"}, {"id": "resume"}], catalog, chosen={"knowledge": 1, "resume": 9})
    assert picked[0]["project_id"] == catalog.projects[1].project_id and picked[1]["project_id"] == first
