"""模型只标编号。这里用替身模型核对服务端的否决、兜底和“字都来自原文”。样本全部虚构。"""
import json
import re
from pathlib import Path

import pytest

from proofpilot.domain import resume_assist
from proofpilot.domain.candidate_materials import Inputs, organize_sources
from proofpilot.domain.material_adapters import parse_bytes

FIXTURES = Path(__file__).parents[1] / "fixtures" / "resumes"
# 每份样本先写好的期望：项目各给一段能认出它的字，m是本人做的，o是别人做的。
GOLD = json.loads((FIXTURES / "gold.json").read_text("utf-8"))


def load(name):
    return Inputs(materials=[{"kind": "resume", "text": parse_bytes(name, (FIXTURES / name).read_bytes())["text"]}])


def ids(prompt):
    """提示里的“原句 -> 编号”。"""
    return {text.strip(): int(number) for number, text in re.findall(r"\[(\d+)\]([^\[\n]*)", prompt)}


def model(answer):
    async def call(user_prompt, **_):
        table = ids(user_prompt)
        return answer(lambda part: next(n for text, n in table.items() if part in text), table), {}
    return call


@pytest.mark.parametrize("name", GOLD)
async def test_a_model_claiming_everything_cannot_hand_over_teammate_work(name):
    greedy = model(lambda _, table: {"projects": [{"title": 1, "mine": list(table.values())}]})
    result, _ = await resume_assist.organize(load(name), greedy)
    mine = " ".join(p["contribution"] for p in result["projects"])
    assert not [part for part in GOLD[name]["o"] if part in mine]


@pytest.mark.parametrize("name", GOLD)
def test_rules_alone_find_every_project_and_never_take_teammate_work(name):
    projects = organize_sources(load(name))[0]["projects"]
    assert len(projects) == len(GOLD[name]["p"])
    assert not [part for part in GOLD[name]["o"] if any(part in p["contribution"] for p in projects)]


async def test_model_redraws_projects_but_every_word_comes_from_the_source():
    source = "项目经历\n网关改造\n用Go重写了转发层\n后来顺手做了个压测小工具\n能画出延迟曲线\n"
    answer = model(lambda at, _: {"projects": [
        {"title": f"[{at('网关改造')}]", "name": "网关改造", "mine": [str(at("转发层"))]},
        {"title": at("压测小工具"), "name": "压测小工具", "mine": [at("压测小工具"), at("延迟曲线")]},
    ]})
    result, _ = await resume_assist.organize(Inputs(text=source), answer)
    assert result["method"] == "model"
    assert [p["name"] for p in result["projects"]] == ["网关改造", "压测小工具"]
    for project in result["projects"]:
        for key in ("name", "contribution", "quote"):
            assert all(part in source for part in re.split("[；，\n]", project[key])), (key, project[key])


async def test_invented_name_is_replaced_by_the_title_line():
    answer = model(lambda at, _: {"projects": [{"title": at("订单工具"), "name": "亿级交易中台", "mine": [at("重试")]}]})
    result, _ = await resume_assist.organize(Inputs(text="项目名称：订单工具\n我负责重试。"), answer)
    assert result["projects"][0]["name"] == "订单工具"


async def test_group_work_without_grounds_waits_for_confirmation_with_a_reason():
    source = "项目名称：导诊助手\n团队共4人，本人担任队长。\n设计了两级分类流程。\n前端是王磊做的。"
    answer = model(lambda at, _: {"projects": [{
        "title": at("导诊助手"), "mine": [at("队长"), at("两级分类"), at("王磊")], "note": [at("团队共4人")],
        "reason": at("队长"),
    }]})
    project = (await resume_assist.organize(Inputs(text=source), answer))[0]["projects"][0]
    assert project["contribution"] == "本人担任队长"
    assert project["unstated"] == project["likely"] == "设计了两级分类流程"
    assert "本人担任队长" in project["hint"]
    assert "王磊" in project["exclusions"] and not project["shared"]


async def test_role_line_is_grounds_and_is_not_listed_as_work():
    source = "项目名称：问答机器人\n角色：检索负责人，4人团队\n用BM25做混合检索\n前端由另外两位同学完成"
    answer = model(lambda at, _: {"projects": [{
        "title": at("问答机器人"), "mine": [at("角色"), at("4人团队"), at("混合检索"), at("另外两位")],
    }]})
    project = (await resume_assist.organize(Inputs(text=source), answer))[0]["projects"][0]
    assert project["contribution"] == "用BM25做混合检索"
    assert project["basis"].startswith("材料里写着“角色") and "同学" in project["exclusions"]


async def test_missed_repeated_and_out_of_range_numbers_fall_back_to_rules():
    source = "项目名称：订单工具\n我负责重试。\n队友负责页面。\n项目名称：日志脚本\n我写了解析器。"
    answer = model(lambda at, _: {"projects": [
        {"title": at("订单工具"), "mine": [at("重试"), 999], "others": [at("重试")]},
    ]})
    result, _ = await resume_assist.organize(Inputs(text=source), answer)
    first, second = result["projects"]
    assert first["contribution"] == "我负责重试" and first["exclusions"] == "队友负责页面"
    assert second["name"] == "日志脚本" and second["contribution"] == "我写了解析器"


@pytest.mark.parametrize("reply", [None, [], {"projects": "无"}, {"projects": [{"title": 999, "mine": ["甲"]}]}])
async def test_unusable_reply_keeps_the_rule_result(reply):
    body = load("report_md.md")

    async def call(**_):
        return reply, {}

    result, _ = await resume_assist.organize(body, call)
    assert result["method"] == "rules"
    assert result["projects"] == organize_sources(body)[0]["projects"]


def test_scanned_text_with_stray_line_breaks_is_joined():
    projects = organize_sources(load("scanned_wrap.txt"))[0]["projects"]
    assert "写入Neo4j数据库" in projects[0]["contribution"] + projects[0]["unstated"]
    assert "赵磊完成" in projects[0]["exclusions"]


def reference(name):
    """按规则认出的项目分组来模拟一个会出错的模型：分组在提示里的编号上表达。"""
    body = load(name)
    text = resume_assist.rules._PROJECT_NAME.sub(r"\1：", resume_assist.rules.redact(body.materials[0].text))
    segments, _ = resume_assist._segments([("resume", None, text)])
    groups: dict[int, list[int]] = {}
    for number, seg in segments.items():
        if seg["line"].block is not None:
            groups.setdefault(seg["line"].block, []).append(number)
    return body, [{"title": members[0], "mine": members} for members in groups.values()]


FAULTS = {
    "行号越界": lambda projects: {"projects": [{**p, "mine": [*p["mine"], 0, -3, 9999, "第二行"]} for p in projects]},
    "只有越界行号": lambda projects: {"projects": [{"title": 9999, "mine": [8888]}]},
    "同一行归给两个项目": lambda projects: {"projects": [
        {**p, "mine": p["mine"] + projects[(i + 1) % len(projects)]["mine"][:3]} for i, p in enumerate(projects)]},
    "别人的事标成本人": lambda projects: {"projects": projects},
    "只回一部分行": lambda projects: {"projects": [{**p, "mine": p["mine"][::2]} for p in projects]},
    "只回一个项目": lambda projects: {"projects": projects[:1]},
    "返回空": lambda projects: {},
    "项目列表为空": lambda projects: {"projects": []},
    "超时": lambda projects: None,
}


def measure(name, projects):
    gold = GOLD[name]
    mine = " ".join(p["contribution"] for p in projects)
    kept = " ".join(str(p.get(k, "")) for p in projects
                    for k in ("contribution", "unstated", "shared", "exclusions", "result", "stack"))
    text = " ".join(p["name"] + p["quote"] + p["contribution"] + p["unstated"] for p in projects)
    return {"找到的项目": sum(key in text for key in gold["p"]), "项目数偏差": abs(len(projects) - len(gold["p"])),
            "认对": {f for f in gold["m"] if f in mine}, "丢掉": {f for f in gold["m"] if f not in kept},
            "别人算成本人": [f for f in gold["o"] if f in mine]}


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("name", GOLD)
async def test_a_faulty_model_never_does_worse_than_rules(name, fault):
    body, projects = reference(name)

    async def call(**_):
        return FAULTS[fault](projects), {}

    got = measure(name, (await resume_assist.organize(body, call))[0]["projects"])
    base = measure(name, organize_sources(body)[0]["projects"])
    assert not got["别人算成本人"]
    assert got["找到的项目"] >= base["找到的项目"] and got["项目数偏差"] <= base["项目数偏差"]
    assert got["认对"] >= base["认对"], base["认对"] - got["认对"]
    assert got["丢掉"] <= base["丢掉"], got["丢掉"] - base["丢掉"]
