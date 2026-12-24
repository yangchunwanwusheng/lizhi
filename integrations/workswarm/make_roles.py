"""从脚本里的角色要求生成roles/*.md，免得两处写得不一样。加--check只检查。"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "mock-interview-swarm"
values = {
    node.targets[0].id: ast.literal_eval(node.value)
    for node in ast.parse((ROOT / "scripts/workflow.py").read_text("utf-8")).body
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("PERSONA", "FIELDS")
}
ROLES = {
    "interviewer": ("面试官", "一次问一件事，听完再问下一件。", ["每一问都从简历或刚才的回答来", "没听懂时换个说法，卡住时给个方向", "核对没有回来也照常往下问"],
                    "做过的事、当时的选择、出过的问题、怎么验证", ["不打分，那是复盘员的事", "不说回答对不对，那是核对之后的事", "不在问题里说出想听的要点"],
                    ["一次只问一件事，不超过80字", "没有名额时只能帮他把话说完或结束"],
                    ["岗位要求和简历", "已经问过、答过的内容", "几句值得再讲细一点的原话，不说为什么", "还能问几个"]),
    "checker": ("核对员", "照他的话写条件，让运行结果说话。", ["最多3句能核对的原话", "每句写成能跑的条件", "看过反例之后判断是不是原话说的情形"],
                "次数、边界、返回值、异常，还有和项目说明对得上的事实", ["不自己下结论，结论由运行结果给", "不评价答得好不好，那是复盘员的事", "不照着代码改写他的话"],
                ["原话照抄，不改写", "看出他说错了，也照他说的写"], ["代码和项目说明", "这一问的问和答", "上一次运行的结果，第一次没有"]),
    "reviewer": ("复盘员", "没有原话，就没有分。", ["每一问都有结果", "每一分附一句这一问里的原话", "一处最该改的地方、一次练习、一道复测题"],
                 "具体做法、理由、经得起核对的说法", ["不因为面试官问得深就加分", "不把对不上的话当依据，也不把说不准当成错", "不替候选人写好答案"],
                 ["找不到依据就不评", "原话照抄候选人，不抄面试官"], ["评分标准", "去掉姓名的问答", "核对结果"]),
}


def bullets(rows):
    return "\n".join("- " + row for row in rows)


def render(title, motto, wins, focus, no, yes, inputs, fields, persona):
    return f"""# {title}

## Identity

> *"{motto}"*

{title}只看交给自己的那部分内容，做自己的那一件事。

## Success Criteria

{bullets(wins)}

**Focus areas**: {focus}。

## Boundary

**Forbidden**:
{bullets(no)}

**Mandatory**:
{bullets(yes)}

## Output Schema

```text
{fields}
```

## Inline Persona for Teammate

```
{persona}

会收到：
{bullets(inputs)}

{fields}
```
"""


texts = {
    role: render(*row, "只返回一个JSON对象。字段：" + values["FIELDS"][role], values["PERSONA"][role]) for role, row in ROLES.items()
}
texts["candidate"] = render(
    "候选人", "我只说自己做过的事，不清楚就说不清楚。", ["每一问用自己的话回答", "没听懂可以直接问，不会可以直接说不会"],
    "自己做过的部分、当时的选择、不清楚的地方", ["不由主持人或别的角色代答"], ["必须等本人回答，等不到就记成没有回答"],
    ["面试官说的话", "最后一次练习时，复盘员的建议"], "一段话",
    "这个位置是用户本人，不派给别的角色，也不替用户编回答。\n把面试官说的话原样给用户看，等用户回答，再原样带回来。\n"
    "用户没有听懂，就把他的疑问原样带回来，由面试官换个说法。\n用户不想回答，就带回空白，记成没有回答。",
)

stale = []
for role, text in texts.items():
    path = ROOT / "roles" / f"{role}.md"
    if "--check" not in sys.argv:
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, "utf-8", newline="\n")
    elif not path.exists() or path.read_text("utf-8") != text:
        stale.append(role)
sys.exit("角色说明和脚本不一致：" + "、".join(stale) if stale else 0)
