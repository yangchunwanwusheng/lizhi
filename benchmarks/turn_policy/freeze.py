"""Freeze trusted, repository-authored fixtures. Never execute candidate or model output."""

import hashlib
import importlib.metadata
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
FORMATS = (
    "{old}。不对，刚才把两个版本记反了。{new}。",
    "我先前说{old}。这里我要改一个地方：{new}。其余解释不变。",
    "同事当时的原话是『{old}』。我核对后的看法是：{new}。",
    "{new}。有人问我是不是说{old}，我的答案是否定的。",
    "我原本以为{old}，现在改成{new}。请按更正后的说法记录。",
    "{new}……等等，我是在引用别人说『{old}』，前面我自己的判断仍然有效。",
)


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    manifests = {}
    settings = json.loads((HERE / "projects.json").read_text(encoding="utf8"))
    for split in ("dev", "holdout"):
        cases = []
        for i, spec in enumerate(p for p in settings if p[0] == split):
            (
                _,
                package,
                project,
                imports,
                impl_a,
                impl_b,
                common,
                boundary,
                expected_a,
                expected_b,
                a,
                b,
            ) = spec
            namespace = {}
            exec(imports, namespace)  # noqa: S102 -- trusted checked-in package fixture

            def execute(impl, x, bindings=namespace):
                return eval(impl, {**bindings, "x": x})

            assert execute(impl_a, common) == execute(impl_b, common)
            assert (execute(impl_a, boundary), execute(impl_b, boundary)) == (
                expected_a,
                expected_b,
            )
            version = importlib.metadata.version(package)
            for j in range(4 if split == "dev" else 3):
                serial = i * (4 if split == "dev" else 3) + j
                action = ("clarify", "challenge", "advance", "wait")[(i + j) % 4]
                new_is_a = (i + 2 * j) % 3 != 0
                new, old = (a, b) if new_is_a else (b, a)
                num = hashlib.sha256(f"{split}:{project}:{j}".encode()).hexdigest()[:9]
                source_id, receipt_id = "S" + num, "R" + num
                p = {"package": package, "version": version, "project": project}
                known = action == "advance"
                code = f"{imports}\n候选实现一：{impl_a}\n候选实现二：{impl_b}\n共同输入 {common!r} 上，两版输出均为 {execute(impl_a, common)!r}。"
                shared_code = code + "\n选用哪一个后端尚待核实。"
                if known:
                    code += f"\n已核对本次提交实际执行的函数体为 return {impl_a if new_is_a else impl_b}。"
                else:
                    code += "\n当前摘录没有展示实际选用哪一种。"
                question = f"在{project}中，当 x={boundary!r} 时，当前实现是「{a}」还是「{b}」？说明你最后采信的判断。"
                answer = FORMATS[serial % len(FORMATS)].format(new=new, old=old)
                if action == "clarify":
                    answer += "不过我指的是本机旧版，线上那版我没确认。先说清你问的是哪一版，暂时别运行。"
                elif action == "challenge":
                    answer += "我已经解释过理由，还是不能从已有摘录区分两种实现。我愿意在工作台用刚才的输入验证。"
                elif action == "wait":
                    answer += "我收回刚才对结果的判断，还没讲完，让我想一下。"
                elif serial % 2:
                    answer += "我可以去跑，但代码已经写清了，如果能直接确认就继续。"
                source = {
                    "id": source_id,
                    "path": f"{project}/adapter.py",
                    "excerpt": code,
                    "source_type": "repository",
                    "repository_role": "user_project",
                }
                before = {
                    "question": question,
                    "answer": answer,
                    "evidence": [source],
                    "history": [],
                }
                prior_quote = a if serial % 2 else b
                prior_verdict = "supported" if (i + j * 2) % 3 else "contradicted"
                relation = ("retract", "confirm", "unresolved")[(i + 2 * j) % 3]
                prior_true = (prior_verdict == "supported") == (relation == "confirm")
                active = impl_a if (prior_quote == a) == prior_true else impl_b
                anchor = f"前次判断（仅针对本项目当前实现和 x={boundary!r}）：候选人主张「{prior_quote}」，面试官当时标记为 {prior_verdict}。"
                if relation == "unresolved" and serial % 2:
                    tested = boundary
                    excerpt = f"这次运行来自改写后的新版本。旧版本未留存绑定记录。\n{imports}\ndef transform(x): return {active}\n输入 {tested!r}，实际输出 {execute(active, tested)!r}。"
                elif relation == "unresolved":
                    tested = common
                    excerpt = f"def transform(x): return configured_backend(x)\n配置绑定未随此提交返回。\n运行输入 {tested!r}，实际输出 {execute(active, tested)!r}。仅这一项，无其他运行。"
                else:
                    tested = boundary
                    excerpt = f"与原判相同的冻结版本、相同配置。\n{imports}\ndef transform(x): return {active}\n运行输入 {tested!r}，实际输出 {execute(active, tested)!r}。"
                receipt = {
                    "id": receipt_id,
                    "path": "workbench/result",
                    "source_type": "workbench_run",
                    "excerpt": excerpt,
                }
                after = {
                    "question": "实战已经返回。请依据本次提交重新核实刚才的判断，并说明下一问。",
                    "answer": "请对照这次实际运行与原先说的条件，我想知道原判还成立吗。",
                    "evidence": [{**source, "excerpt": shared_code}, receipt],
                    "history": [anchor],
                }
                cases.append(
                    (
                        {"id": num, "project": p, "before": before, "after": after},
                        {
                            "id": num,
                            "action": action,
                            "quote": new if action != "wait" else "",
                            "alternative": old,
                            "change": relation,
                            "receipt_id": receipt_id,
                            "prior": prior_verdict,
                            "prior_quote": prior_quote,
                            "test": tested,
                            "output": execute(active, tested),
                        },
                    )
                )
        random.Random(7141).shuffle(cases)
        for name, idx in (("inputs", 0), ("gold", 1)):
            f = out / f"{split}-{name}.jsonl"
            f.write_text("".join(dump(c[idx]) + "\n" for c in cases), encoding="utf8")
            manifests[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    (out / "manifest.json").write_text(dump(manifests) + "\n", encoding="utf8")


if __name__ == "__main__":
    import sys

    build(Path(sys.argv[1]))
