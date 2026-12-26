"""固定样本逐份核对：项目名、本人做的、别人做的、待认领的。样本全部虚构。"""
from pathlib import Path

import pytest

from proofpilot.domain.candidate_materials import Inputs, organize_sources
from proofpilot.domain.material_adapters import parse_bytes

FIXTURES = Path(__file__).parents[1] / "fixtures" / "resumes"

# 每个项目依次是：项目名、本人做的、别人做的、团队一起做的、待认领的。空元组表示这一栏必须为空。
EXPECTED = {
    "report_md.md": [
        ("校园二手书交易平台", ("订单模块", "库存扣减", "书籍详情缓存"), ("周宇航", "推荐算法", "陈可", "前端页面"), (), ()),
        ("课程资料问答助手", ("500字切块", "top5", "30个问题"), (), (), ()),
    ],
    "solo_plain.txt": [("短链接服务", ("短链生成", "缓存热点短链", "避免雪崩"), (), (), ())],
    "pdf_wrapped.txt": [
        ("智能工单分派系统", ("工单分类模型", "提升到89%"), ("队友刘畅", "整体架构设计"), (), ("设计了模型灰度发布流程",)),
        ("校园失物招领小程序", ("云函数", "关键词搜索"), (), (), ()),
    ],
    "mixed_en.md": [
        ("LLM Eval Harness", ("evaluation harness", "JSON Schema", "拦下"), (), (), ()),
        ("RAG客服机器人", ("retrieval service", "召回和重排"), ("my teammate Li Lei", "韩梅梅"), (), ("Deployed with Docker Compose",)),
    ],
    "table_style.md": [
        ("医疗问答知识库", ("文档切分和向量检索",), ("孙浩", "钱进"), (), ()),
        ("秒杀系统", ("库存预扣",), (), (), ()),
        ("图书馆座位预约", ("预约接口和超时释放",), ("周强", "吴磊"), (), ()),
    ],
    "many_projects.txt": [
        ("企业知识库问答", ("检索链路", "召回评测"), ("王磊", "李娜"), (), ()),
        ("多智能体代码审查工具", ("审查、测试两个智能体", "超时重试"), (), (), ()),
        ("外卖订单中台", ("订单状态机",), ("张伟",), ("刘洋",), ()),
        ("课程选课系统", ("选课并发控制",), ("陈晨", "杨帆"), (), ()),
        ("日志分析脚本", (), (), (), ("用Python解析Nginx日志并生成日报",)),
        ("个人博客", ("Hugo",), (), (), ()),
    ],
    "no_roles.txt": [
        ("在线考试系统", (), (), (), ("使用Spring Boot和MySQL", "实现了题库管理与自动组卷", "接入了Redis缓存考试状态")),
        ("天气查询App", (), (), (), ("调用公开接口展示未来七天天气",)),
    ],
    "team_only.txt": [("智慧社区平台", (), (), ("社区报修系统", "数据库设计"), ("前端使用Vue开发",))],
    "word_table.docx": [
        ("宿舍报修系统", ("后端接口和工单状态流转",), ("马超", "何静"), (), ()),
        ("论文检索助手", ("向量索引", "引用标注"), (), (), ()),
    ],
    "browser_print.pdf": [
        ("用户画像特征平台", ("失败重试", "对账脚本", "脏数据"), ("郑凯",), (), ("设计了特征血缘记录表",)),
        ("课程论文摘要生成器", ("T5模型", "ROUGE"), (), (), ()),
    ],
}


def draft(name):
    text = parse_bytes(name, (FIXTURES / name).read_bytes())["text"]
    return organize_sources(Inputs(materials=[{"kind": "resume", "text": text}]))[0]


@pytest.mark.parametrize("name", EXPECTED)
def test_projects_and_ownership(name):
    projects = draft(name)["projects"]
    assert [p["name"] for p in projects] == [row[0] for row in EXPECTED[name]]
    for project, (title, mine, others, shared, unstated) in zip(projects, EXPECTED[name], strict=True):
        for key, wanted in (("contribution", mine), ("exclusions", others), ("shared", shared)):
            assert all(part in project[key] for part in wanted), (title, key, project[key])
            assert wanted or not project[key], (title, key, project[key])
        # 队友的工作一个字都不能记到本人名下。
        assert not any(part in project["contribution"] for part in others), title
        assert tuple(filter(None, project["unstated"].split("；"))) == unstated, title


def test_profile_fields():
    assert "大三在读" in draft("report_md.md")["education"]
    assert "大三在读" in draft("word_table.docx")["education"]
    assert "大四" in draft("table_style.md")["education"]
    assert draft("solo_plain.txt")["role"] == "后端开发工程师"
    assert not draft("report_md.md")["conflicts"]
    first = draft("report_md.md")["projects"][0]
    assert first["basis"].startswith("材料里写着“我（林知远）") and "优秀项目" in first["result"]
    assert draft("report_md.md")["projects"][1]["basis"] == "材料标明“个人项目”"


@pytest.mark.parametrize(
    ("text", "teammate"),
    [
        ("项目名称：网关（个人项目）\n张伟负责鉴权，做了限流。", "限流"),
        ("项目名称：网关（个人项目）\n他负责鉴权。", "鉴权"),
        ("项目名称：网关\n个人职责：\n- 王磊写了限流模块", "限流"),
        ("项目名称：网关\n分工：\n张伟：鉴权\n王磊：限流", "限流"),
    ],
)
def test_teammate_work_is_never_mine(text, teammate):
    project = organize_sources(Inputs(text=text))[0]["projects"][0]
    assert teammate not in project["contribution"]


PASTED = """陈默
某工业大学　计算机科学与技术　本科　2023.09-2027.06

技能：Python、FastAPI、PostgreSQL

项目一：命名转换库（个人项目）
- 用Python写的命名转换库，没有第三方依赖
- 单复数用规则表加不规则词表

项目二：校园活动报名后端（三人）
- 我负责报名接口和名额扣减，另外两位同学做前端和后台管理
"""


def test_school_and_name_never_become_part_of_a_project():
    """粘贴的简历常常没有小标题。姓名和学历写在最前面，不能算成第一个项目里做的事。"""
    draft = organize_sources(Inputs(text=PASTED))[0]
    first, second = draft["projects"]
    assert draft["education"].startswith("某工业大学") and "Python" in draft["skills"]
    assert first["name"] == "命名转换库" and first["contribution"].startswith("用Python写的")
    assert not any(word in first["quote"] for word in ("陈默", "工业大学"))
    assert second["contribution"] == "我负责报名接口和名额扣减" and second["exclusions"] == "另外两位同学做前端和后台管理"


@pytest.mark.parametrize("line", [
    "某大学校园跑腿平台　2024.03-2024.06",
    "我在某大学读本科，这学期写了一个跑腿平台",
    "用计算几何的办法算两块地重叠多少",
])
def test_lines_about_the_work_stay_with_the_project(line):
    """只有明明白白的学历行才搬走，提到学校的作品和叙述还留在项目里。"""
    draft = organize_sources(Inputs(text=line + "\n项目一：跑腿平台（个人项目）\n- 用Redis做了限流"))[0]
    assert not draft["education"] and line in "".join(p["quote"] for p in draft["projects"])


def test_a_pasted_resume_without_any_project_title_keeps_the_school_apart():
    draft = organize_sources(Inputs(text="王小满\n某理工大学　软件工程　硕士在读\n我负责订单接口的开发，用Redis缓存热门商品"))[0]
    assert draft["education"] == "某理工大学　软件工程　硕士在读"
    assert "大学" not in draft["projects"][0]["contribution"] and "订单接口" in draft["projects"][0]["contribution"]


BARE = """林小夏
软件工程 本科 2026年6月毕业

项目经历
重试工具库二次开发
技术栈：Python
个人职责：
- 我负责封装重试的停止条件和等待时间
- 监控面板由同学负责
结果：接口超时率从3%降到0.4%

检索重排优化
- 我负责重排
- 成果：答对率从61%提到78%
"""


def test_a_project_name_without_a_date_is_not_dropped():
    """项目名没写日期、也不叫什么系统和平台，照样是一个项目，后面还有别的项目时不能丢。"""
    draft = organize_sources(Inputs(text=BARE))[0]
    first, second = draft["projects"]
    assert (first["name"], second["name"]) == ("重试工具库二次开发", "检索重排优化")
    assert first["contribution"] == "我负责封装重试的停止条件和等待时间" and first["exclusions"] == "监控面板由同学负责"
    assert first["result"] == "接口超时率从3%降到0.4%" and first["stack"] == "Python"
    assert second["contribution"] == "我负责重排" and second["result"] == "答对率从61%提到78%"
    assert draft["education"].startswith("软件工程 本科")


def test_a_story_before_the_first_named_project_is_kept():
    draft = organize_sources(Inputs(text="项目经历\n我负责了订单接口的重试，超时以后先查再补。\n\n校园问答系统\n- 我负责检索和重排\n"))[0]
    assert [p["name"] for p in draft["projects"]] == ["校园问答系统", "项目经历"]
    assert "订单接口的重试" in draft["projects"][1]["contribution"]


@pytest.mark.parametrize("head", ["难点与收获", "技术亮点", "核心功能"])
def test_a_heading_inside_a_project_does_not_start_another(head):
    draft = organize_sources(Inputs(text=f"项目经历\n订单中台　2025.03-2025.06\n- 我负责下单接口\n\n{head}\n- 我处理了重复下单\n"))[0]
    assert [p["name"] for p in draft["projects"]] == ["订单中台"]
    assert "重复下单" in draft["projects"][0]["contribution"]


def test_a_company_above_the_job_title_is_not_a_project():
    draft = organize_sources(Inputs(text="实习经历\n某某科技\n后端开发实习生　2025.03-2025.06\n- 我负责对账脚本\n"))[0]
    assert [p["name"] for p in draft["projects"]] == ["后端开发实习生"]


@pytest.mark.parametrize("text", [
    "项目经历\n校园问答系统\n个人职责：我写检索和重排，做了两百条标注集。结果：前五条命中率从61%提到78%",
    "项目：校园问答系统。技术栈：Python。个人职责：我写检索和重排，做了两百条标注集。结果：前五条命中率从61%提到78%。",
])
def test_the_result_written_on_the_same_line_is_not_repeated_as_work(text):
    project = organize_sources(Inputs(text=text))[0]["projects"][0]
    assert project["name"] == "校园问答系统" and project["result"] == "前五条命中率从61%提到78%"
    assert "两百条标注集" in project["contribution"] and "命中率" not in project["contribution"]


def test_a_thesis_is_a_project_and_not_a_degree():
    draft = organize_sources(Inputs(text="教育背景\n某大学 本科 2022.09-2026.06\n\n项目经历\n本科毕业设计：面向课程的问答　2025.10-2026.05\n- 我负责检索\n"))[0]
    assert len(draft["projects"]) == 1 and "问答" in draft["projects"][0]["name"]
