# 砺知

**你说错自己代码的那一刻，它真跑一遍，让你自己找到那一行。**

砺知（初赛作品名：纯知），会答疑、会带路的AI面试官，给找AI岗位的人练面试用。团队：HEUwings。

**评委三分钟看法**

1. 看视频：`demo/demo_video.mp4`，三分钟以内。
2. 看一整场，不用密钥：在仓库目录运行`docker compose up -d --wait`，打开 http://127.0.0.1:5175/ ，点“看一场完整的面试”。这是接上真实模型录下来的，不是现场生成。说错的那句可以亲手核对：点“说错了，真跑一遍”，再点“不信？自己再跑一遍”，这一步是在你电脑上现跑的，断线只请求1次，超时请求3次。
3. 自己动手，也不用密钥：点顶栏“找错位”，选“脑内代码”，猜几道题。猜完它指出和哪一行想的不一样，再把两版代码各跑一遍。
4. 亲手面一场：在`.env`里填一个百炼密钥，再运行一次第2步的命令，照[第七节](#七核心功能使用说明)走。一场纯文字面试实测0.48元和0.78元。

没有密钥时，答疑、带路、当场核对和换问法都不工作，页面会标明。

## 一、GitHub项目仓库地址

https://github.com/yangchunwanwusheng/lizhi

许可证Apache-2.0。没有公开的在线体验地址，请按第六节在本机启动，一条Docker命令就够。

## 二、项目简介

**给谁用。** 正在找AI岗位的人。项目里的代码越来越多是和AI一起写的，跑得通，面试官一问却说不清。

**现有的练法差在哪。** 题库式的练习，题未必是他的项目，卡住了多半换下一题。已经有工具能读项目出题、分级提示。还少见的有两样：他随口说的一句关于代码的话，当场跑给他看；面完换什么问法，由他试过再定。

**砺知怎么做。** 先读本人的简历、项目、目标岗位和公开仓库，再拿他自己的项目来面。三件事：

1. **陪他面完一场。** 听不懂可以反问，卡住了先缩小问题，再给线索，最后讲明白。答得稳就往深里问，接不住就放慢。**说到自己的代码，它真跑一遍：** 他说“只要请求出错都会重试三次”，后台把这个函数跑一遍，再拿结果回来，请他自己找是哪一行。模型负责听懂这句话、安排情形，对错按执行记录定；跑不出结论就直说。它会说错：拿没见过的公开仓库测了六批，最近一批由没参与开发的AI来判，50个函数里说错11个，多数不是把结果说错，是漏写了条件，或者安排了现实里不会发生的情形。
2. **面试官知道什么，放在一处管。** 简历、公司、招聘信息、开源仓库、面试过程、往期复盘和本人的偏好，都是一条条有出处的条目，能改、能停用、能撤回。40道新题，该给的材料给对39题，不该给的一条没混进去。
3. **面完一场，换个面法再试。** 智能体从这场的记录和反馈里提出新问法，能排练的先排练，没变差才拿去下一场试用。试完把两种问法各自的结果摆出来，留不留由本人定。

## 三、核心功能

|功能|说明|主要代码|
|---|---|---|
|答疑|术语、题意、“我这样说对吗”、怎么答、公司情况，当场回应。能跑的去跑，公司的事材料里没有就直说不知道|`backend/proofpilot/domain/guide.py`|
|带路|缩小、线索、讲明白，三级台阶。看过提示才答出的，复盘里写明|`guide.py`|
|节奏|连着讲清就加深，接连吃力就放慢，剩下的时间重新排，总时长不变|`tempo.py`、`interview_plan.py`|
|当场核对|他说了能跑的话，认得出是哪段代码的，后台拿来真跑。他问了、面试官答应了的，一定有回话|`live_check.py`、`services/jiuwen/agents/spot.py`|
|案卷|材料按项目、版本和状态管理，每一问记下给了什么、没给什么|`casefile.py`、`services/jiuwen/context/`|
|改面法|教练提出，排练员试问，核对员查有没有照做，考官盲判。没变差的下一场试用|`approach.py`、`tryout.py`、`services/jiuwen/coach/`|
|实战工作台|写代码、运行、交卷，执行结果带回面试|`api/routers/workbench.py`|
|单独练的三样|脑内代码、当场对质、你走之后。想错的地方隔天换一段代码再考|`mind.py`、`duel.py`、`echo.py`、`gaps.py`|

没写目录的文件都在`backend/proofpilot/domain/`。

## 四、提交包结构

```text
DEMO-HEUwings-砺知/
├── README.md                     本文件
├── docs/
│   ├── architecture.md           系统架构设计
│   ├── technical_solution.md     核心技术方案
│   ├── deployment.md             部署说明
│   └── third_party.md            第三方依赖、模型和素材声明
├── demo/
│   └── demo_video.mp4            演示视频
├── ecosystem/
│   └── ecosystem_report.md       生态使用与贡献说明
└── presentation/
    └── defense.pptx              答辩PPT
```

## 五、材料清单与状态

|材料|文件|状态|
|---|---|---|
|源代码、README、示例数据|第一节的仓库|https://github.com/yangchunwanwusheng/lizhi|
|演示视频|`demo/demo_video.mp4`|已放在包里|
|答辩PPT|`presentation/defense.pptx`|已放在包里|
|技术方案与部署说明|`docs/`|已写|
|生态使用与贡献说明|`ecosystem/ecosystem_report.md`|已写|

## 六、运行说明

### 环境要求

二选一：

- Docker Desktop，或带Compose插件的Docker Engine。镜像约占2.6GB磁盘。
- 不用Docker：[uv](https://docs.astral.sh/uv/)和Node.js 22。Python由uv自己下载。

### 1）同步依赖

用Docker时不用做，Windows的启动脚本也会自己装。Linux和macOS：

```bash
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
```

### 2）配置环境变量

不配也能启动，按准备好的提纲走完一场。要用答疑、带路、当场核对和改面法，把`.env.example`复制成`.env`，填三项：

```text
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_KEY=你的密钥
MODEL=qwen3.8-flash
```

换别家兼容OpenAI接口的服务，也只用改这三项，但没有逐个试过。

### 3）启动服务

```bash
docker compose up -d --wait
```

不用Docker的话，Windows：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

Linux和macOS：

```bash
backend/.venv/bin/python scripts/studio.py
```

### 4）访问前端

|启动方式|地址|
|---|---|
|Docker|http://127.0.0.1:5175/|
|脚本|http://127.0.0.1:18962/|

国内下载慢、端口被占、起不来，见[部署说明](docs/deployment.md)。

## 七、核心功能使用说明

没有密钥，先点“看一场完整的面试”。那是接上真实模型录下来的一整场，和演示视频是同一次录制。候选人和项目是虚构的，他的话由AI照事先写好的要点代答，不是真人；面试官的话当场生成，没有脚本；两边的话一个字没改。点上面一排按钮，直接跳到讲术语、给提示、当场核对、换问法这几处。当场核对的那一句，下面有“不信？自己再跑一遍”，同一段代码在你电脑上现跑，换一种情形看结果变不变。

自己走一遍：

1. 点“用示例项目体验”。材料已经备好，不用注册。
2. 看一眼这场的安排，环节和时间都能调，点“开始面试”。
3. 答一两题。反问一句“这里的幂等是指什么？”，再说一句“我不太确定，给点提示”。
4. 说一句能跑的话，和视频里那句是同一段代码：“查订单那个函数，只要请求出错，它都会重试三次，我这样理解对吗？”。面试官答应真跑一遍，面试继续。半分钟左右有结果，下一个空当它会告诉你：每次都连不上的时候只请求了一次，没有重试，再问你是哪一步让它这样的。没跑出结论也会直说。
5. 打开“面试官知道什么”，看这一问参考了哪几条材料。
6. 点“结束”，看复盘，点几下反馈。学完以后能看到“原来会这样问，现在会这样问”。
7. 再开一场，开头写着这场会试哪一条。面完看两种问法各自的结果，点“留着”或“不要”。

第3、4步和第6步的学习、第7步要接模型。没接模型时，其余步骤照常，页面会标明用的是准备好的问法。

## 八、赛题要求对照表

|要求|对应位置|证据|
|---|---|---|
|作品原创，核心不是第三方项目|[技术方案](docs/technical_solution.md)第8节|第三方代码占0.23%，逐个文件列在[依赖声明](../third_party.md)|
|核心流程完整，有1～2个端到端场景|本文件第七节|场景一：带着自己的项目面完一场并看复盘。场景二：按反馈改面法，下一场试用|
|Web或CLI可以直接操作|本文件第六节|Web页面；执行引擎另有命令行|
|智能体能规划、能执行、能协作|[技术方案](docs/technical_solution.md)第3节，[架构](docs/architecture.md)第3节|`services/jiuwen/`|
|架构合理、模块清楚|[架构](docs/architecture.md)第2、7节|同左|
|能独立运行，有环境说明和一键启动|[部署说明](docs/deployment.md)|2026年12月24日实测，从零构建349秒，四个容器首次起来38秒|
|连续稳定30分钟，多位评委轮流用|[部署说明](docs/deployment.md)第7节|两个账号同时用30分钟，1313个请求没有一个失败（2026年12月25日凌晨的一版，不接模型）|
|有引导和预设示例|本文件开头和第七节，[部署说明](docs/deployment.md)第5节|“看一场完整的面试”和“用示例项目体验”，不用注册和上传|
|出错能处理、能恢复|[技术方案](docs/technical_solution.md)第7节，[部署说明](docs/deployment.md)第7节|`backend/tests/`、`services/jiuwen/tests/`|
|示例数据|[部署说明](docs/deployment.md)第6节|仓库内2个示例项目、40个函数|
|写明已知限制和后续规划|[技术方案](docs/technical_solution.md)第9节|同左|
|整体架构图|[架构](docs/architecture.md)第2节|同左|
|openJiuwen真正用在核心链路|[生态说明](ecosystem/ecosystem_report.md)第一部分|关掉工作流服务，答疑、带路、核对和学习都没有了|
|生态资产和issue、PR|[生态说明](ecosystem/ecosystem_report.md)第二部分|两个Skill已上架，已合并7项PR；另有agent-core 6项、agent-plugin 1项在等评审|
|既有基础和本次新增分开写|[技术方案](docs/technical_solution.md)第8节|仓库提交记录|
|第三方代码不超过30%|[依赖声明](../third_party.md)|0.23%，按字节0.38%|
|依赖、模型、API的名称、版本、来源、许可证和作用|[依赖声明](../third_party.md)|由脚本从锁文件生成|
|外部数据声明，示例数据脱敏|[部署说明](docs/deployment.md)第6节|示例材料都是编的，没有真人信息|
|开源许可证|仓库`LICENSE`|Apache-2.0，四张学习卡除外（CC BY-SA 4.0）|
|商业价值|[技术方案](docs/technical_solution.md)第10节|收费方式是设想，没有收入数据|
