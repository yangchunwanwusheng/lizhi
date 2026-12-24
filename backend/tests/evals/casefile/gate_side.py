"""在智能体服务的环境里跑取材和案卷这一关，和现场走的是同一段代码。由run.py调用，标准输入收、标准输出回。"""

import asyncio
import contextlib
import io
import json
import logging
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "services/jiuwen"))


async def main(rows):
    from agents.retrieval import bounded_retrieval
    from context import gate as rules
    from context.component import CasefileComponent
    from context.contract import tokens

    for name in ("RECENT", "TITLES"):  # 只在比参数时用，平时按代码里的
        setattr(rules, name, int(os.environ.get("CASE_" + name) or getattr(rules, name)))
    gate, out = CasefileComponent(), []
    for row in [rows[0], *rows]:  # 第一条只用来预热
        read = await bounded_retrieval(row["evidence"], "", max(8, len(row["evidence"])), "eval")
        inputs = {**read, "history_text": "\n".join(f"- {h}" for h in row["history"]), "question": row["question"], "answer": row["answer"]}
        spans = []
        for _ in range(5):
            began = time.perf_counter()
            given = await gate.invoke({**inputs, "casefile": row["casefile"]}, None, None)
            spans.append((time.perf_counter() - began) * 1000)
        # 去掉处理器：清单照样送到，但没有人核对和挑选，书架上的内容原样接在后面。
        inputs["digest"] = "\n\n".join([inputs["digest"], *(r["text"] for r in row["casefile"]["shelf"])])
        plain = "\n".join([inputs["digest"], inputs["history_text"]])
        text = "\n".join([given["digest"], given["history_text"]])
        out.append({"text": text, "tokens": tokens(text), "plain": plain, "plain_tokens": tokens(plain), "ms": statistics.median(spans),
                    "record": given["record"], "others": [tokens(t) for t in row["others"]]})
    return out[1:]


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    data = json.loads(sys.stdin.buffer.read())
    with contextlib.redirect_stdout(io.StringIO()):
        done = asyncio.run(main(data))
    sys.stdout.buffer.write(b"\n@@" + json.dumps(done, ensure_ascii=False).encode())
