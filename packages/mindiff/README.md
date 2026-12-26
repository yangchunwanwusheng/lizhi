# mindiff

找出你以为的代码和实际的代码差在哪一行。

你押几道题：这种情况下，这个函数会怎样？它把函数真的跑一遍，对照你的回答，指出你在哪一行想错了、你把它想成了什么。只用Python标准库，不联网，不需要模型。

## 安装

需要Python 3.11或更新。还没有发布到PyPI，从仓库安装。在仓库根目录运行：

```shell
python -m pip install ./packages/mindiff
```

## 先试一次

把下面这段存成`retry.py`。

```python
import asyncio


async def call_model(client, payload, attempts=3):
    for attempt in range(attempts):
        try:
            return await client.post("/v1/chat", json=payload, timeout=10)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2**attempt)
```

不需要准备`client`，也不会真的发请求。没给出来的外部对象会换成替身，替身轮流返回结果、抛异常、一直不响应，看你的函数怎么办。

```shell
mindiff --lang zh retry.py::call_model
```

假如你记得“出错就会重试”，三道题会依次选a、c、a。最后一道是这样的：

```text
  第3题
  当
    • client.post每次都抛出ConnectionError
  这个函数会怎样？
    a  调用client.post → 等待1秒 → 调用client.post → 等待2秒 → 调用client.post
       抛出ConnectionError
    b  调用client.post
       抛出ConnectionError
    n  都不是    ?  说不准
```

答完给出结论：

```text
  你脑中的代码和仓库里的代码，差在第8行。

              try:
                  return await client.post("/v1/chat", json=payload, timeout=10)
    -         except Exception:   ← 你以为
    +         except TimeoutError:   ← 实际
                  if attempt == attempts - 1:
                      raise

  你以为: 任何异常都会在这里被接住
  实际: 只接住TimeoutError，其他异常直接抛出
```

连接断开时，这个函数一次都不会重试。

## 命令行

|命令|做什么|
|---|---|
|`mindiff retry.py`|列出文件里值得问的函数，选一个|
|`mindiff retry.py::call_model`|直接问这个函数。类里的方法写成`文件.py::类名.方法名`|
|`mindiff --diff`|只问和`HEAD`相比改动过的函数，适合提交前用。也可以写`--diff main`|
|`mindiff check`|检查一句话对不对|
|`mindiff learn`|检验一条误解规则值不值得收|

选项字母后面加`?`表示没把握，单独一个`?`表示说不准。`--strict`让发现错位时退出码不为0，`--json 结果.json`把结果写进文件，`--lang en`换成英文。

`check`用两个Python表达式描述一句话：什么情况下，应该看到什么。

```shell
mindiff --lang zh check retry.py::call_model --when "fails('client.post') == 'ConnectionError'" --expect "count('client.post') == 1"
```

```text
  成立
  核对了8种情形，共探查33种。
  代码改成下面这样，这句话就不再成立: 任何异常都会在这里被接住
```

最后一行是在验这个检查管不管用。它把代码改成另一种样子再跑一遍，检查确实会报错，才说“成立”。改了也看不出差别的，会说“没有真正检验到”。表达式里能用的名字见`mindiff check --help`。

## 在Python里用

```python
import asyncio
from pathlib import Path

from mindiff import Diagnosis, build_deck, next_question, submit, verdict

ANSWERS = iter([0, 2, 0])  # 演示用，三道题依次选a、c、a。换成你自己的界面


async def main():
    deck = await build_deck(Path("retry.py").read_text(encoding="utf-8"), "call_model")
    state = Diagnosis()
    while question := next_question(deck, state):
        print(question["number"], "；".join(question["conditions"]))
        submit(deck, state, question["scenario"], question["options"][next(ANSWERS)]["id"])
    result = verdict(deck, state.answers)
    if result["kind"] == "gap":
        found = deck.variant(result["variant"])
        print(f"第{deck.origin_line + found['line'] - 1}行。你以为：{found['belief']}。实际：{found['fact']}。")


asyncio.run(main())
```

```text
1 `client.post`每次都没有响应
2 `client.post`每次都抛出`ConnectionError`；用同样的参数连续调用两次
3 `client.post`每次都抛出`ConnectionError`
第8行。你以为：任何异常都会在这里被接住。实际：只接住`TimeoutError`，其他异常直接抛出。
```

`verdict`的`kind`有三种：`gap`找到差在哪一行，`aligned`对得上，`unclear`说不清。`deck.dump()`可以存成JSON，之后用`Deck.load()`接着问，不用重跑。

## 换成自己的沙箱

默认在本机另起一个Python进程运行，**它不是安全沙箱**。要跑不信任的代码，先换成隔离的环境。交给`use_executor`一个函数就行，下面用Docker，断网、只读、没有特权。

```python
import asyncio
import json
import tempfile
from pathlib import Path

from mindiff import NotAskable, build_deck, use_executor

LIMITS = ["--network=none", "--read-only", "--tmpfs=/tmp", "--cap-drop=ALL", "--security-opt=no-new-privileges",
          "--memory=256m", "--pids-limit=48", "--user=65534:65534"]


async def in_docker(runner: str, task: dict, timeout: float) -> dict:
    """runner是探查器源码，从标准输入收任务，往标准输出写结果。"""
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "runner.py").write_text(runner, encoding="utf-8")
        process = await asyncio.create_subprocess_exec(
            "docker", "run", "--rm", "-i", *LIMITS, "-e", "PYTHONHASHSEED=0", "-v", f"{folder}:/work:ro",
            "python:3.11-slim", "python", "-s", "-P", "-X", "utf8", "/work/runner.py",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        try:
            out, _ = await asyncio.wait_for(process.communicate(json.dumps(task).encode()), timeout + 10)
        except TimeoutError:
            process.kill()
            raise NotAskable("too_slow") from None
    if process.returncode:
        raise NotAskable("crashed")
    return json.loads(out)


async def main():
    use_executor(in_docker)
    deck = await build_deck(Path("retry.py").read_text(encoding="utf-8"), "call_model")
    print("找到", len(deck.variants), "种容易记错的地方")


asyncio.run(main())
```

```text
找到 9 种容易记错的地方
```

这个例子超时以后只结束了`docker`命令，容器还可能留着。产品里用的是[直接调Docker接口的版本](../../backend/proofpilot/domain/mind_sandbox.py)，不管成败都会删掉容器。

## 写一条误解规则

自带的误解不够用时，可以用一对代码加一条：代码写成什么样，别人会以为是什么样。存成`rule.json`。

```json
{
  "id": "or-default",
  "pattern": "$d.get($k, $v)",
  "rewrite": "($d.get($k) or $v)",
  "belief": "{d}里的值是空的或0时，也会换成{v}",
  "fact": "只有键不存在时才用{v}"
}
```

- `$d`这样的记号匹配任意一个表达式，同名的必须是同一段代码。
- 单独占一行的`$x`匹配一条语句，`$$body`匹配几条语句，一条没有也算。
- `belief`和`fact`里的`{d}`会换成匹配到的代码。

再准备`settings.py`：

```python
def page_size(options, fallback=20):
    size = options.get("size", fallback)
    if size > 50:
        size = 50
    return size
```

带上规则再问，依次选c、b、a：

```shell
mindiff --lang zh settings.py::page_size --rules rule.json
```

```text
  你脑中的代码和仓库里的代码，差在第2行。

      def page_size(options, fallback=20):
    -     size = (options.get("size") or fallback)   ← 你以为
    +     size = options.get("size", fallback)   ← 实际
          if size > 50:
              size = 50
```

规则写得对不对，不用争，拿别的代码来考。把下面三个函数存成`samples/defaults.py`：

```python
def page(rows, options):
    size = options.get("size", 20)
    if size > 50:
        size = 50
    return rows[:size]


def top(scores, options):
    k = options.get("k", 3)
    if k > len(scores):
        k = len(scores)
    return sorted(scores, reverse=True)[:k]


def allow(used, options):
    limit = options.get("limit", 5)
    return used < limit
```

```shell
mindiff --lang zh learn rule.json --corpus samples
```

```text
  or-default
  ✓ 写法有效
  ✓ 换到别的代码也成立  (count=3, needed=2)
  ✓ 能认出持这种误解的人  (before=0.0, after=0.972, needed=0.6)
  ✓ 不误伤理解正确的人  (alarm_before=0.0, alarm_after=0.014, others_before=0.949, others_after=0.926)
  收录：换到没见过的代码里也成立。出题时用--rules带上它。
```

后两项由程序模拟作答，每个模拟的人都有一成概率答错，不是真人的数据。小数会随版本变。不写`--corpus`时用自带的示例函数来考，那里没有用到`.get`默认值的写法，这条规则会得到“不收录”。

大家写的规则放在[rules](rules/README.md)，每条一个目录，默认不启用。CI会把每一条重新检验一遍。

## 已知限制

- 只支持Python，一次看一个函数或方法。文件不超过200KB。
- 没有分支、循环和外部调用的函数问不出什么，会直接说明。
- 外部对象是替身，不知道真实服务会返回什么。它回答的是“这段代码遇到这种情况会怎么做”，不是“线上会不会发生”。
- 用到`eval`、`exec`和解释器内部属性的代码不会执行。
- 最多用7秒处理器时间，按钟表最长等24秒，还没跑完就放弃。
- “差在哪一行”从常见误解里挑最符合你回答的一种。你的想法不在里面时，它可能说不清，也可能指到相近的一行。

## 开发

```shell
uv --directory packages/mindiff run --locked pytest -q
```

欢迎提交新的误解规则和问不了的函数，见[贡献说明](../../CONTRIBUTING.md)。许可证是[Apache-2.0](LICENSE)。
