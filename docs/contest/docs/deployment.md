# 部署说明

## 1. 简介

砺知（初赛作品名：纯知）是会答疑、会带路的AI面试官。它由四个部分组成：页面、后端、openJiuwen工作流服务和数据库。推荐用Docker一条命令启动。不配模型密钥也能启动并走完一场文字面试。

## 2. 环境依赖

|方式|需要|
|---|---|
|Docker（推荐）|Docker Desktop，或带Compose插件的Docker Engine；约2.6GB磁盘|
|不用Docker|[uv](https://docs.astral.sh/uv/)、Node.js 22。Python由uv下载：后端3.13，工作流服务3.12|

2026年12月24日在同一台Windows电脑上实测，不配密钥：

|项目|数值|
|---|---|
|Docker从零构建，不用缓存|349秒，主要看网速|
|四个容器首次起来|38秒|
|四个容器冷启动|31秒|
|镜像|工作流1.05GB、后端887MB、PostgreSQL 435MB、页面241MB|
|四个容器空闲时的内存|共约460MB|
|不用Docker，照README从干净目录装|216秒打开页面；25日又装一次，238秒|
|不用Docker，再次启动|15秒（25日）|
|GitHub的Linux机器上，从零一条命令起来|148秒（25日）|

## 3. 配置项

把`.env.example`复制成`.env`再改。全部留空也能启动。

|变量|作用|不填会怎样|
|---|---|---|
|`BASE_URL`、`API_KEY`、`MODEL`|兼容OpenAI接口的模型服务。换别家只用改这三项|按准备好的提纲面试，不会追问、答疑、当场核对和学习|
|`DASHSCOPE_API_KEY`|语音听写和播报|只有文字|
|`JWT_SECRET_KEY`|登录凭证密钥|自动生成并存在数据卷里|
|`POSTGRES_PASSWORD`、`JIUWEN_SERVICE_TOKEN`|数据库口令、服务间令牌|用仓库里的默认值，只适合本机|
|`COMPOSE_WEB_PORT`、`COMPOSE_API_PORT`、`COMPOSE_JIUWEN_PORT`、`COMPOSE_POSTGRES_PORT`|本机端口|5175、8000、8091、5433|
|`PYPI_INDEX`、`NPM_REGISTRY`、`BASE_REGISTRY`|构建时的下载源|官方源|

密钥只在后端和工作流服务里使用，不会发到页面。

## 4. 部署步骤

### 4.1 获取源码

```bash
git clone https://github.com/yangchunwanwusheng/lizhi.git
cd lizhi
```

用Docker的话，直接跳到4.7。

### 4.2 安装依赖

Windows的启动脚本会自己装，跳到4.5。Linux和macOS：

```bash
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
```

### 4.3 构建页面

```bash
npm --prefix frontend run build
```

### 4.4 配置模型（可选）

```text
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_KEY=你的密钥
MODEL=qwen3.8-flash
```

面试官要解释、提示、换方向时用的型号，和复盘用的型号，可以另填。留空时，接百炼的用`qwen3.7-plus-2026-05-26`，接别家的沿用`MODEL`。别家服务没有逐个试过。请求经你自己的网关转给百炼的，再把`DASHSCOPE_URL`填成网关地址，砺知才认得出对面是百炼。

### 4.5 启动

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

```bash
backend/.venv/bin/python scripts/studio.py
```

### 4.6 检查

打开 http://127.0.0.1:18962/api/system/ready 。没配模型时，`llm_configured`是`false`、`workflow_state`是`offline`，这是正常的。配好之后应为`true`和`ready`。

### 4.7 Docker

```bash
docker compose up -d --wait
```

打开 http://127.0.0.1:5175/ 。停止用`docker compose down`，数据还在；加`-v`会连数据一起删。

国内下载慢时换源：

```powershell
$env:PYPI_INDEX='https://pypi.tuna.tsinghua.edu.cn/simple'; $env:NPM_REGISTRY='https://registry.npmmirror.com'
docker compose up -d --wait
```

```bash
PYPI_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple NPM_REGISTRY=https://registry.npmmirror.com docker compose up -d --wait
```

基础镜像也下不动时，把`BASE_REGISTRY`设成可信的Docker Hub镜像站，写到`/library`为止。

## 5. 使用说明

### 入口

|方式|地址|
|---|---|
|Docker|http://127.0.0.1:5175/|
|脚本|http://127.0.0.1:18962/|

### 体验流程

没有密钥，先点“看一场完整的面试”，看接上模型以后录下来的一整场。候选人和项目是虚构的，他的话由AI照事先写好的要点代答，不是真人；面试官的话当场生成，没有脚本。他说错的那句，点“不信？自己再跑一遍”，同一段代码在这台机器上现跑，不用模型。

1. 点“用示例项目体验”。
2. 看计划，点“开始面试”。
3. 答题、反问、要提示，说一句能跑的话让它去核对。
4. 点右上角的“本子”，在“这一场”里看这一问用了哪几条材料，再到“面试官知道什么”改一条或停用一条。
5. 点“结束”，看复盘，留下反馈，说一句你想怎么被问。
6. 过几分钟，看“下一场会这样面你”：学到了什么，依据你的哪句话。拿不准的它先问你。
7. 再开一场，看开头写着这一场会怎么面你。有一条在试用时，面完点“留着”或“不要”。

### 预设示例输入

|想看什么|输入|需要模型|
|---|---|---|
|答疑|这里的幂等是指什么？|是|
|当场核对|查订单那个函数，只要请求出错，它都会重试三次，我这样理解对吗？|是|
|带路|我不太确定，给点提示|是|
|调节奏|问得简单一点|是|
|脑内代码|首页点“60秒猜一段代码”|否|

当场核对那一句说的是示例项目里的`fetch_order`，和演示视频里核对的是同一段代码。听到面试官答应去跑后，可以继续作答。后台结果就绪后，在后续轮次里听反馈。示例反例是每次都连不上的时候只请求了一次，没有重试。2026年12月26日接真实模型连着试过5次，5次都有结论、都对，用时30到44秒。此后修正了对重试次数的理解，同一句开发示例又测7次，都找到了反例，用时30.1至35.7秒。[各次计时和答复](../../../benchmarks/live_check/records/demo-repeat.json)可核对。这段时间只算核对本身。另一场页面走查中，第4轮承诺，到第11轮才把结果说出来，间隔约93秒。模型输出会波动，没跑出结论时也可能只收到说明。

### 主要API

|接口|作用|
|---|---|
|`GET /api/system/ready`|服务和模型是否就绪|
|`POST /api/studio/interview-plan/{mission_id}`|生成或调整计划|
|`POST /api/studio/interview-session/{mission_id}/answer`|交一次回答|
|`POST /api/studio/interview-session/{mission_id}/control`|暂停、要提示、调难度|
|`GET /api/casefile/{mission_id}`|面试官知道什么|
|`GET /api/interview-checks/{mission_id}/{session_id}`|当场核对的结果|
|`GET /api/approaches`|学到的问法|
|`GET /api/studio/report/{mission_id}`|复盘|

## 6. 示例数据

|数据|来源|规模|
|---|---|---|
|内置示例项目|团队为演示写的代码和项目描述，其中的指标是示例内容，不是实测|2个|
|脑内代码的题目|团队自己写的函数，在仓库`packages/mindiff/src/mindiff/corpus/`|40个|
|学习卡|由AI模型写并审阅，没有经过人工复核，在仓库`corpus/agent-app-dev/`|8张|
|模拟候选人|由模型扮演，材料是编的，只用于评测，不含真人信息|6位开发用模拟候选人，每批各一场。另3位留出候选人未运行|
|录制里的候选人|演示视频和“看一场完整的面试”用同一次录制。候选人和项目是虚构的，他的话由AI照事先写好的要点代答，不是真人|1次录制，两场|
|试用时的候选人|虚构的简历，由AI在页面上现场代答，不是真人。代码用的是公开仓库`invl/retry`|30轮、22轮各1场。30轮那场中途换过版本，另有1轮输出格式错误|

没有训练模型，也没有用外部数据集。学习卡参考的公开文档、许可证和改动写在`corpus/agent-app-dev/SOURCES.md`。用户自己上传的材料只存在自己部署的数据库里，配了模型后，用到的片段会发给所配的模型服务。

## 7. 稳定性与体验保障

|情况|表现|
|---|---|
|没有密钥或模型不可用|文字面试照常走完，页面标明用的是准备好的问法|
|语音不可用|退回文字，已经说的不丢|
|关页面、断网|回来从原处继续|
|重启或重建容器|另做两次恢复演练，分别耗时10.8秒和34.5秒。两次均保留会话和原回答，重发没有增加记录，之后均可续答。|
|可选模型文件下不到|10秒连不上就跳过，不影响构建|
|接入模型的连续运行|接入真实模型，两个脚本账号并发使用30.4分钟。共答192问，635个请求0失败。作答请求耗时中位2.886秒，最慢6.621秒。其余请求中最慢的一次是复盘，23.313秒。[请求计时](../../../benchmarks/stability/model.json)|
|接模型的复盘与重启|用合成材料和事先写好的回答，两账号各答96问。15次复盘均返回成功，学习任务都完成。重启演练另计，71.1秒后服务恢复，原会话和3条回答保留，重发同一请求没有新增记录，随后成功答第4问。|
|离线容器连续运行|12月27日，Docker四个容器不接模型。两个账号同时使用30.3分钟，作答490次，1280个请求0失败。全部请求耗时中位数61毫秒，最长1601毫秒。[请求计时](../../../benchmarks/stability/docker.json)|
|从旧备份恢复|开了撤权日志，已撤回的材料不会回来；没开，会回来；日志丢了，后端拒绝启动。命令见下|
|给多人使用|先换掉默认口令和执行方式，见仓库`docs/deployment.md`。默认在受限的子进程里跑用户代码，不是隔离边界；给多人用时叠加仓库里的`docker-compose.isolated.yml`，每次执行开一个一次性容器，不联网、只读、限内存|

### 备份和恢复

在Docker里，日志放在单独的数据卷`/journal`，不跟数据库的卷混在一起。下面用Bash写。Windows请用Git Bash，并先运行`export MSYS_NO_PATHCONV=1`；Windows PowerShell 5.1的`>`会写坏备份文件。

全新安装、启动之后，先建日志：

```bash
docker compose exec -T api /app/.venv/bin/python -m proofpilot.domain.revocations /journal/withdrawals.sqlite
```

再在`.env`里写上`COMPOSE_REVOCATION_JOURNAL=/journal/withdrawals.sqlite`，让后端重新读配置：

```bash
docker compose up -d --wait api
```

备份数据库：

```bash
docker compose exec -T postgres pg_dump -U proofpilot -Fc proofpilot > backup.dump
```

恢复。它会先删掉现在的库，动手前确认`backup.dump`是要的那份：

```bash
docker compose stop api
docker compose exec -T postgres dropdb -U proofpilot --force proofpilot
docker compose exec -T postgres createdb -U proofpilot proofpilot
docker compose exec -T postgres pg_restore -U proofpilot -d proofpilot --exit-on-error < backup.dump
docker compose up -d --wait api
```

2026年12月24日照这几步演练过：备份之后撤回一份材料、删掉一场面试，再恢复旧备份。

|怎么恢复|结果|
|---|---|
|不带撤权日志|已撤回的材料会回来|
|带上撤权日志|已撤回的材料没有回来|
|开了保护，日志文件却丢了|后端拒绝启动，报“撤权日志缺失”。把原来的日志放回去再启动|

`docker compose down -v`会连日志的卷一起删。

## 8. 常见问题

|现象|怎么办|
|---|---|
|端口被占|用第3节的端口变量换一个|
|卡在下载|按4.7换源。Docker Desktop里设过代理的，确认代理还能用|
|容器`unhealthy`|`docker compose logs api`、`docker compose logs jiuwen`看最后几行|
|提问像念提纲|没读到模型配置，按4.6检查|
|浏览器不让用麦克风|只有HTTPS和本机地址可以用|
|PowerShell不让运行脚本|用上面带`-ExecutionPolicy Bypass`的命令|
