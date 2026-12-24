# 评测怎么做

这类产品最容易出的错有两种：你明明懂，它说你错了；你明明错了，它没看出来。前一种更伤人，所以每项评测都把两种错分开数。

## 结果

|问题|数字|数据|
|---|---|---|
|脑内代码能不能找对那一行|待填|模拟作答|
|完全理解代码的人被冤枉的比例|待填|模拟作答|
|当场对质，说对的话被判错的比例|待填|自动出题，真假由执行决定|
|当场对质，说错的话被放过的比例|待填|自动出题，真假由执行决定|

数字填进来时会写明模型、日期、题数和区间。**目前没有真人学习效果的数据。** 模拟作答和自动出题只能说明判得准不准，不能说明用了之后会不会进步。

## 脑内代码：让程序扮演作答的人

[simulate.py](../packages/mindiff/src/mindiff/simulate.py)造出一批作答的人。每人心里装着某一版代码，按那一版的真实行为答题，另有一定概率手滑。看引擎能不能把那一版找出来，以及心里装着原代码的人有多少被说成有误解。

不需要模型，不需要密钥，自己就能跑。把下面存成`rate.py`：

```python
import asyncio
from pathlib import Path

from mindiff import build_deck
from mindiff.infer import SELF
from mindiff.simulate import rate

source = Path("packages/mindiff/src/mindiff/corpus/call_with_retry.py").read_text("utf-8")
deck = asyncio.run(build_deck(source, "call_with_retry"))
print("懂的人", rate(deck, SELF, users=60, slip=0.1))
for v in deck.variants:
    print(v["line"], v["family"], rate(deck, v["id"], users=60, slip=0.1))
```

```shell
uvx --from ./packages/mindiff python -X utf8 rate.py
```

`identified`是找对了那种误解的比例，`same_line`是至少找对了行的比例，`flagged`是被说成“有误解”的比例。对懂的人，`flagged`就是冤枉率。

## 当场对质：真假由执行决定的考卷

[exam.py](../services/jiuwen/evolve/exam.py)自动出题。真话取自原代码在一类情形里的共同表现，假话取自某种误解、并且执行能推翻它。模型只把话改成口语，再由另一次请求核对意思没变，变了就不用。所以不需要人工标注，换一份代码就能再出一套。

这样出的题和调试时看过的题分开保存。为了某一套题改过之后，那一套就不能再当成绩。

跑这份考卷要调用模型，会产生费用。

## 其他对照实验

[benchmarks/](../benchmarks)里是面试话轮、中文听写和旧版题库的对照实验，各自有说明。它们对应的是写下来时的版本，不代表现在的成绩。
