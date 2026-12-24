# 砺知

砺知（初赛作品名：纯知），会答疑、会带路的AI面试官。每面完一场，它会照本人的反馈换一种更合适的问法。团队：HEUwings。

## 一、GitHub项目仓库地址

https://github.com/yangchunwanwusheng/lizhi

## 二、项目简介

找AI岗位的人，项目越来越多是和AI一起写的。跑得通，面试官一问却说不清。

一般的模拟面试只管出题和打分，卡住了就换下一题。砺知先读本人的简历、项目和目标岗位，再拿本人自己的项目来面：听不懂可以反问，卡住了会给台阶，答得稳就问深一点。面完以后，它从本人的原话和反馈里学到下一场该换什么问法，先拿真实经历过的时刻试过，胜出的才用。

关于代码的说法不靠模型判断，真的跑一遍，以执行结果为准。

## 三、核心功能

|功能|说明|
|---|---|
|会答疑、会带路的面试官|当场解释术语和题意；卡住时先缩小问题，再给线索，最后用本人的项目讲明白；看过提示才答出的，复盘里写明|
|跟着人走的节奏|按最近几次回答放慢或加深，每个环节结束时重排剩下的时间，并说出为什么|
|一处管住的上下文|简历、岗位、公司、项目、面试经过、复盘和本人偏好都是一条条有出处的条目，本人可以改、停用、撤回。贴一个公开仓库链接就自动读|
|学会怎么面你|教练提建议，拿真实时刻排练，考官不知道哪句是新的，程序按规则决定用不用|
|当场核对|说了能跑的话，后台真跑，稍后告诉你结果|
|单独练的三样|脑内代码、当场对质、你走之后。想错的地方隔天换一段代码再考|

## 四、提交包结构

```text
DEMO-HEUwings-砺知/
├── README.md                     本文件
├── docs/
│   ├── architecture.md           系统架构设计
│   ├── technical_solution.md     核心技术方案
│   ├── deployment.md             部署说明
│   └── third_party.md            第三方依赖声明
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
|源代码|上面的仓库地址|转公开后就能打开|
|演示视频|`demo/demo_video.mp4`|待填|
|答辩PPT|`presentation/defense.pptx`|待填|
|技术方案与部署说明|`docs/`|已写，数字待填|
|生态使用与贡献说明|`ecosystem/ecosystem_report.md`|已写，数字待填|
|在线体验地址|无|没有公开部署，请按下一节在本机启动|

## 六、运行说明

### 环境要求

二选一：

- Docker Desktop，或带Compose插件的Docker Engine。约2.6GB磁盘。
- 不用Docker：[uv](https://docs.astral.sh/uv/)和Node.js 22。Python由uv自己下载。

### 同步依赖

用Docker时不用单独做。不用Docker时，Windows的启动脚本会自己装；Linux和macOS：

```bash
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
```

### 配置环境变量

不配也能启动。要用会追问、答疑、学习的完整功能，把`.env.example`复制成`.env`，填三项：

```text
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_KEY=你的密钥
MODEL=qwen3.8-flash
```

### 启动服务

```bash
docker compose up -d --wait
```

或者：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

```bash
backend/.venv/bin/python scripts/studio.py
```

### 访问前端

|启动方式|地址|
|---|---|
|Docker|http://127.0.0.1:5175/|
|脚本|http://127.0.0.1:18962/|

国内下载慢、端口被占、起不来，见`docs/deployment.md`。

## 七、核心功能使用说明

1. 点“用示例项目体验”，材料已经备好，不用注册。
2. 看一眼这场的安排，可以调环节和时间，点“开始面试”。
3. 答一两题。试着反问一句“这里的幂等是指什么？”，再试一句“我不太确定，给点提示”。
4. 点“结束”，看复盘。
5. 点几下反馈，等它学完，看“原来会这样问，现在会这样问”。
6. 再开一场，开头会写明这一场按你的习惯调整了什么。

第3步的答疑和提示、第5到6步的学习要接模型。没接模型时，第1、2、4步按准备好的提纲走，页面会标明。
