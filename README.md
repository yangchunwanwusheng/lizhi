<div align="center">

<img src="frontend/public/lizhi.svg" width="72" alt="">

# 砺知

**你写的代码，你真的懂吗？**

先猜，再真的跑一遍，差在哪一行当场看见，第二天换个函数再验。

[三分钟跑起来](#三分钟跑起来) · [它怎么判断](docs/how-it-works.md) · [文档](docs/README.md) · [English](README.en.md)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/mind-dark.png">
  <img src="docs/images/mind-light.png" alt="脑内代码的结论页：左边是你以为的except Exception，右边是真实的except TimeoutError，标题写着第8行和你想的不一样">
</picture>

代码越来越多是AI写的，跑得通，面试官一问却说不清。砺知是一个面试练习工具，拿你自己的项目来问你。它检验的是人，不是代码：代码写得好不好它不管，它只管你心里想的和代码真做的，对不对得上。

模拟面试常见的做法，是让模型给回答打分。在这里，**代码会怎样，跑一遍说了算**，模型说的不算。你那句话是不是这个意思、别人听没听懂，这类跑不出来的事才交给模型，并且把依据摆出来给你看。

可以粘贴一个函数，上传一个`.py`文件，也可以放简历、项目文档和公开仓库的链接。代码里用到的数据库、支付接口这类外部服务会自动换成替身，不用准备环境。

## 三个体验

### 脑内代码

猜几道“这种情况下会怎样”。它从你选的答案倒推出你心里的那份代码，和真实的并排放，标出差的那一行。上面那张图里，答题的人以为“出错就会重试”，其实只有超时才重试，连接断开时直接报错，一次都不会重试。

全程不用模型。它从一份常见误解的目录里找最符合你回答的一种，目录里没有的想法，它会说看不出来，或者指到相近的一行。

### 当场对质

用一句话说你的代码会怎样，程序当场跑给你看。说错了，给出推翻它的那一次运行。反过来，面试官也会说几句，有真有假，看你会不会跟着点头。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/duel-dark.png">
  <img src="docs/images/duel-light.png" alt="当场对质：面试官说付款出错时会调用db.mark，程序跑出反例，标出第12行只接住ConnectionError">
</picture>

> **还没上线，正在合并**：你说错一句，它会还原出你心里的那份代码，和真实代码并排放。你点头，才记进错位清单，之后换到别的代码里再考你。

### 你走之后

你讲完项目就走了，留在屋里的人怎么转述你？三位没看过你简历的AI听众听完各自转述，拍板的人只看得到转述。你最想让对方记住的几件事，一件一件看丢在了哪一步。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/echo-dark.png">
  <img src="docs/images/echo-light.png" alt="你走之后：想让对方记住3件事，传到了1件，逐件标出是没说出口、没听明白还是被带走了">
</picture>

### 第二天再验

上面三个体验里发现的每一处“你以为”，都可以记进一张**错位清单**。当天重做不算。从第二天起，看错代码的，换个函数考同一种误解；没讲清楚的，重新讲给新的听众。隔几天再验两次，都过了才划掉。

除了这三个体验，还能练一场完整的技术面试：按你的材料追问，中途可以动手写代码，结束后逐题复盘。

<!-- 动图位置：30秒，从粘贴代码到看见差在哪一行。合并后录 -->

## 三分钟跑起来

需要[uv](https://docs.astral.sh/uv/)和Node.js 22。不需要密钥，不需要Docker。第一次要下载依赖，时间看网速。

Windows：

```powershell
git clone https://atomgit.com/yangchunwanwu/proofpilot-jiuwen.git
cd proofpilot-jiuwen
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

Linux和macOS：

```bash
git clone https://atomgit.com/yangchunwanwu/proofpilot-jiuwen.git
cd proofpilot-jiuwen
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python scripts/studio.py
```

打开 http://127.0.0.1:18962/ ，点“60秒猜一段代码”。

||不配密钥|配了模型密钥|
|---|---|---|
|脑内代码|完整可用，可以放自己的代码|题面更像人话|
|当场对质|听面试官说，判断真假|自己说一句，当场核对|
|你走之后|看一份录好的，页面上写明|讲自己的项目，现场听转述|
|面试|按准备好的提纲问，能做代码题，能复盘|顺着你的回答追问，逐题讲评，可以用语音|

能配哪些模型、怎么换端口、数据存在哪、怎么用Docker，见[快速开始](docs/quickstart.md)。

**只想在终端里试一下？** 克隆之后一条命令，不用装别的：

```shell
uvx --from ./packages/mindiff mindiff --lang zh packages/mindiff/src/mindiff/corpus/call_with_retry.py::call_with_retry
```

脑内代码背后的引擎叫[mindiff](packages/mindiff/README.md)，只用Python标准库，可以单独拿去用。

## openJiuwen用在哪

openJiuwen是一套开源的智能体框架，负责编排工作流、运行智能体和调用工具。砺知的面试、对质、转述和复盘讲评都跑在[openJiuwen](https://github.com/openJiuwen-ai/agent-core) `0.1.19.post3`上，代码在`services/jiuwen/`。整理简历和代码题里的助手比较简单，由后端直接调模型，不在下表里。

|用到的组件|在这里干什么|代码|去掉会怎样|
|---|---|---|---|
|`Runner`|一个进程一个，运行全部工作流和智能体，用完释放会话|[runtime.py](services/jiuwen/workflows/runtime.py)的`WorkflowRuntime`|下面几行全部停用，面试、对质、转述退回上表“不配密钥”那一列|
|`Workflow`、`LLMComponent`、`ToolComponent`|面试的每一轮：核对请求、读材料、生成、检查引用|[graphs.py](services/jiuwen/workflows/graphs.py)的`build_workflow`|面试退回固定提纲，不会顺着回答追问|
|`Workflow`的并行分支和流式输出|三位听众同时听、同时转述，听完一位显示一位|[echo.py](services/jiuwen/agents/echo.py)的`graph`|“你走之后”只能看录好的|
|`ReActAgent`和`LocalFunction`工具|检查员自己决定跑哪种情形来核对你的话，看完结果再决定要不要继续|[duel.py](services/jiuwen/agents/duel.py)的`Checker`|对质里“自己说一句”用不了|
|`AgentRail`|限制检查员的次数，得出看法就停；断网和限流时接着刚才的地方重试|[duel.py](services/jiuwen/agents/duel.py)的`Budget`和`__aenter__`|检查员可能一直试下去，一次断网就要从头来|
|`ReActAgent`按需取证|追问前自己挑一处代码再读，默认关闭，由你在本场打开|[retrieval.py](services/jiuwen/agents/retrieval.py)的`_select_evidence`|只用事先选好的材料追问|
|`WorkflowComponent`|有了新的执行结果，回头核对之前的判断要不要收回|[receipt_review.py](services/jiuwen/workflows/receipt_review.py)的`ReceiptReview`|跑出来的结果推翻不了面试官先前的判断|
|`LLMCallEvents`回调|记下每次请求实际用了多少token|[server.py](services/jiuwen/server.py)的`lifespan`|不知道一次花了多少|

### 两个Skill

从这里拆出来、能单独用的两个Skill，已在openJiuwen的Agentic Hub上架：

- [执行回执复核](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f) `1.0.0`。你先说“这个测试过不了”，后来它过了，这句话该不该收回？它核对是不是同一次运行、同一个版本，再给出收回、维持或证据不够。产品里，你跑完代码回到面试时，用它核对面试官先前的判断。[源码和用法](services/jiuwen/receipt-review/README.md)
- [规则差异选例](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b) `1.0.0`。“超过100元包邮”和“满100元包邮”，拿90元和110元都试不出差别，它会找出100元这个输入。产品里，面试官追问边界条件时，用它挑一个能分出对错的值。[源码和用法](services/jiuwen/rule-contrast/README.md)

### 提给上游的改动

写给关心openJiuwen的人。做的过程中碰到的框架问题，修好后提回了[openJiuwen/agent-core](https://atomgit.com/openJiuwen/agent-core)。状态截至2026年12月24日：

|改了什么|状态|
|---|---|
|[#4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723) 训练器可以加一道准入检查，只保留通过检验的版本|已合并|
|[#4471](https://atomgit.com/openJiuwen/agent-core/merge_requests/4471) REST表单里的`false`和数字`0`不再丢失|待合入|
|[#4717](https://atomgit.com/openJiuwen/agent-core/merge_requests/4717) 工作流超时，错误里写明是哪一个|待合入|
|[#4634](https://atomgit.com/openJiuwen/agent-core/merge_requests/4634) 一个节点出错时，先收拢同一批任务再抛出|待合入|
|[#4718](https://atomgit.com/openJiuwen/agent-core/merge_requests/4718) 停止执行代码时，连它派生的子进程一起结束|待合入|

产品锁定的版本还不包含这些改动。

## 判得准不准

评测同时看误判和漏判：你明明懂，它说你错了；你明明错了，它没看出来。

> 数字待填，见[评测怎么做](docs/evaluation.md)。目前没有真人学习效果的数据。

## 用之前要知道

- 只能看Python代码。
- 你粘贴的代码会在你自己的电脑上执行。有语法、步数和时间限制，但挡不住有心绕过的人，不要放来路不明的代码。
- 默认配置给一个人本机用。给别人用之前，先读[部署](docs/deployment.md)，**改掉默认口令**。
- 配了模型后，你的材料片段和回答会发给那个模型服务。

全部见[已知限制](docs/limitations.md)。

## 参与

最有用的三种帮忙：告诉我们哪一次判错了；写一条新的误解规则；给一个它问不了的函数。见[贡献说明](CONTRIBUTING.md)。

安全问题请不要公开提，见[安全说明](SECURITY.md)。

## 许可

[Apache-2.0](LICENSE)。早期原型建立在[Yuxi](https://github.com/xerrors/Yuxi)（MIT）上，保留的部分和其他第三方来源写在[NOTICE](NOTICE)里。
