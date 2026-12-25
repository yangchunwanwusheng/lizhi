"""考官知不知道哪句是新的，判得一样吗。

面完一场，改面法小组会拿新旧两种问法请考官选。考官拿到的只有对方的原话和甲乙两句，不告诉它哪句是新的。
这里拿60对真实排练过的问法，每对判四次：不说出处和说出处各两次，两次的甲乙顺序对调。只差有没有那一句说明，别的都一样。

    只重算，不要密钥：python benchmarks/blind_judge/run.py
    重新判一遍（用模型，240次请求）：先按.env.example配好BASE_URL、API_KEY、MODEL，再在services/jiuwen里运行
        uv run --locked python ../../benchmarks/blind_judge/run.py --judge
"""

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAIRS, VOTES = HERE / "pairs.json", HERE / "votes.json"
ORDERS = ("before", "after")  # 哪一句放在前面


def material(pair: dict, first: str, told: bool) -> str:
    second = "after" if first == "before" else "before"
    text = f"面试官刚问：{pair['asked']}\n他答：{pair['said']}\n\nfirst：{pair[first]}\nsecond：{pair[second]}"
    if told:
        about = {"before": "是面试官原来的问法", "after": f"是照这条新要求换过的问法：{pair['line']}"}
        text += f"\n\nfirst{about[first]}。second{about[second]}。"
    return text


async def judge(width: int) -> None:
    sys.path.insert(0, str(HERE.parents[1] / "services" / "jiuwen"))
    from agents.ask import ask
    from coach.crew import EXAMINER, Choice

    votes = json.loads(VOTES.read_text(encoding="utf-8")) if VOTES.exists() else {}
    seats = asyncio.Semaphore(width)

    async def one(pair, first, told):
        key = f"{pair['id']}-{'told' if told else 'blind'}-{first}"
        if key in votes:
            return
        async with seats:
            found = await ask(EXAMINER, material(pair, first, told), Choice, max_tokens=300, temperature=0)
        pick = {"first": first, "second": "after" if first == "before" else "before"}.get(found.pick, "same")
        votes[key] = {"pick": pick, "because": found.because}
        VOTES.write_text(json.dumps(dict(sorted(votes.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")

    pairs = json.loads(PAIRS.read_text(encoding="utf-8"))
    done = await asyncio.gather(*(one(p, first, told) for p in pairs for first in ORDERS for told in (False, True)), return_exceptions=True)
    if wrong := [d for d in done if isinstance(d, BaseException)]:
        print(f"{len(wrong)}次没判成：{type(wrong[0]).__name__}。再运行一次只补没判的。")


def score() -> dict:
    """每种条件：120次里选新句、选旧句、选不出各几次；换了顺序还都选新句的有几对。"""
    pairs, votes = json.loads(PAIRS.read_text(encoding="utf-8")), json.loads(VOTES.read_text(encoding="utf-8"))
    whole = [p for p in pairs if all(f"{p['id']}-{how}-{first}" in votes for how in ("blind", "told") for first in ORDERS)]
    found = {"pairs": len(whole)}
    for how in ("blind", "told"):
        picks = [[votes[f"{p['id']}-{how}-{first}"]["pick"] for first in ORDERS] for p in whole]
        single = Counter(v for two in picks for v in two)
        found[how] = {"new": single["after"], "old": single["before"], "same": single["same"],
                      "wins": sum(two == ["after", "after"] for two in picks), "losses": sum(two == ["before", "before"] for two in picks)}
    return found


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="考官知不知道哪句是新的，判得一样吗")
    parser.add_argument("--judge", action="store_true", help="重新请模型判，会花钱")
    parser.add_argument("--width", type=int, default=6)
    args = parser.parse_args()
    if args.judge:
        asyncio.run(judge(args.width))
    found = score()
    print(f"{found['pairs']}对，每种条件判{found['pairs'] * 2}次")
    for how, name in (("blind", "不说出处"), ("told", "说出处")):
        row = found[how]
        print(f"{name}：选新句{row['new']}次，选旧句{row['old']}次，选不出{row['same']}次；换了顺序都选新句{row['wins']}对，都选旧句{row['losses']}对")
