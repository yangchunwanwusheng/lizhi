# 部署说明

## 1. 简介

砺知（初赛作品名：纯知）是会答疑、会带路的AI面试官。它由四个部分组成：页面、后端、openJiuwen工作流服务和数据库。推荐用Docker一条命令启动。不配模型密钥也能启动并走完一场文字面试。

## 2. 环境依赖

|方式|需要|
|---|---|
|Docker（推荐）|Docker Desktop，或带Compose插件的Docker Engine；约2.6GB磁盘|
|不用Docker|[uv](https://docs.astral.sh/uv/)、Node.js 22。Python由uv下载：后端3.13，工作流服务3.12|

2026年12月24日实测（Windows，Docker Desktop，不配密钥，从头构建）：

|项目|数值|
|---|---|
|构建|4分38秒，主要看网速|
|启动到四个容器就绪|24秒|
|镜像|工作流1.05GB、后端886MB、PostgreSQL 435MB、页面241MB（没下到可选模型时136MB）|
|空闲内存|工作流279MB、后端112MB、PostgreSQL 45MB、页面9MB|

## 3. 配置项

把`.env.example`复制成`.env`再改。全部留空也能启动。

|变量|作用|不填会怎样|
|---|---|---|
|`BASE_URL`、`API_KEY`、`MODEL`|兼容OpenAI接口的模型服务|按准备好的提纲面试，不会追问、答疑、当场核对和学习|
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

1. 点“用示例项目体验”。
2. 看计划，点“开始面试”。
3. 答题、反问、要提示，说一句能跑的话让它去核对。
4. 打开“面试官知道什么”，看这一问用了哪几条材料，改一条或停用一条。
5. 点“结束”，看复盘，留下反馈。
6. 学完后看“原来会这样问，现在会这样问”。
7. 再开一场，看它试了哪一条，面完点“留着”或“不要”。

### 预设示例输入

|想看什么|输入|需要模型|
|---|---|---|
|答疑|这里的幂等是指什么？|是|
|当场核对|不传次数的话默认重试三次就放弃，对吗？|是|
|带路|我不太确定，给点提示|是|
|调节奏|问得简单一点|是|
|脑内代码|首页点“60秒猜一段代码”|否|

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
|模拟候选人|由模型扮演，材料是编的，只用于评测，不含真人信息|6位，2026年12月24日的基线评测|

没有训练模型，也没有用外部数据集。学习卡参考的公开文档、许可证和改动写在`corpus/agent-app-dev/SOURCES.md`。用户自己上传的材料只存在自己部署的数据库里，配了模型后，用到的片段会发给所配的模型服务。

## 7. 稳定性与体验保障

|情况|表现|
|---|---|
|没有密钥或模型不可用|文字面试照常走完，页面标明用的是准备好的问法|
|语音不可用|退回文字，已经说的不丢|
|关页面、断网|回来从原处继续|
|重启或重建容器|账号和记录都在。2026年12月24日实测`restart`和`down`再`up`各一次，都正常|
|可选模型文件下不到|10秒连不上就跳过，不影响构建|
|连续运行30分钟，两个账号同时用|**待补**，由部署测试在2026年12月25日前补|
|给多人使用|先换掉默认口令和执行方式，见仓库`docs/deployment.md`|

## 8. 常见问题

|现象|怎么办|
|---|---|
|端口被占|用第3节的端口变量换一个|
|卡在下载|按4.7换源。Docker Desktop里设过代理的，确认代理还能用|
|容器`unhealthy`|`docker compose logs api`、`docker compose logs jiuwen`看最后几行|
|提问像念提纲|没读到模型配置，按4.6检查|
|浏览器不让用麦克风|只有HTTPS和本机地址可以用|
|PowerShell不让运行脚本|用上面带`-ExecutionPolicy Bypass`的命令|
