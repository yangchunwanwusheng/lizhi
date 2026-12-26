# 系统架构设计

## 1. 设计目标

|目标|怎么保证|
|---|---|
|像一位好面试官，不像题库|能答疑、能带路、能调节奏。每一步能做什么由规则算出来，怎么说由模型决定|
|说的话有依据|引用的材料、他的原话和运行结果，由后端逐条核对。问题里偶尔还会冒出他没说过的事，数字见[技术方案](technical_solution.md)第9.1节|
|提出的人不验收|教练提出问法，考官不知道哪句是新的，最后留不留由本人定|
|本人说了算|材料和问法都看得见、改得了、停得掉。撤回之后不再使用|
|事实不靠模型|归属、授权、次数、执行结果都由后端裁定|
|没有模型也能用|文字面试按准备好的提纲走，页面标明，不把录好的说成现场的|

## 2. 总体架构

### 2.1 架构图

```mermaid
flowchart TB
  user["使用者"] --> page["页面 Vue 3"]
  page -->|HTTP、WebSocket| api

  subgraph backend["后端 FastAPI：管事实和规则"]
    api["接口、账号、授权"]
    guide["答疑和提示<br/>guide.py"]
    tempo["节奏和重排<br/>tempo.py"]
    case["案卷<br/>casefile.py"]
    way["问法和试用<br/>approach.py<br/>tryout.py"]
    live["当场核对<br/>live_check.py"]
    box["受限执行：跑用户代码"]
  end

  subgraph flow["工作流服务 openJiuwen：说话和判断"]
    prep["备课员"]
    turn["面试官 Workflow"]
    gate["CasefileGate<br/>ContextEngine处理器"]
    spot["检查员 ReActAgent"]
    subgraph crew["改面法小组 TeamRuntime"]
      coach["教练"] --> actor["排练员"] --> checker["核对员"] --> judge["考官"]
    end
  end

  engine["执行引擎 mindiff"]
  db[("SQLite或PostgreSQL")]
  llm["模型服务"]

  api --> guide & tempo & case & way & live
  case --> gate --> turn
  guide --> turn
  tempo --> turn
  prep --> api
  live --> spot -->|要跑的情形| box --> engine
  way --> coach
  actor -->|走面试的同一条链路| turn
  api --> db
  flow --> llm
```

### 2.2 分层说明

|层|技术|负责|不负责|
|---|---|---|---|
|页面|Vue 3、TypeScript、Vite|材料、计划、面试间、工作台、复盘|不判断对错，不保存密钥|
|后端|FastAPI、SQLAlchemy，Python 3.13（镜像里是3.12）|账号、材料、授权、计划、允许的动作、保存、裁定|不编排智能体|
|工作流服务|`openjiuwen==0.1.19.post3`，Python 3.12|智能体和工作流|不执行用户代码，不写业务数据库|
|执行引擎|mindiff，只用Python标准库|安排情形、换替身、运行、比较|不调模型|
|数据|本机用SQLite，Docker用PostgreSQL 16|保存材料、场次、执行记录和问法|—|

后端和工作流服务分成两个进程，有两个原因：框架锁定的依赖和后端不同；智能体所在的进程碰不到数据库，也不执行用户代码，出错时影响有限。

用户代码由后端执行，默认在受限的子进程里跑：限制语法、步数和时间，不是隔离边界。给多人用要换成一次性容器。

## 3. 多Agent协作流程

### 3.1 Agent分工

|角色|做什么|怎么管住|实现|
|---|---|---|---|
|备课员|开场后在后台写好各环节的第一问|只写草稿。依据不在材料里的，后端不用，照旧用原来的题面|`agents/prep.py`，后端`prep.py`|
|面试官|提问、答疑、带路、接话|动作只能从后端给的里面选，依据只能来自这一轮的材料|`workflows/graphs.py`的`Workflow`|
|检查员|把他说的话变成要跑的情形，交给后端跑|对错由执行记录定，不由它说|`agents/spot.py`挑出那句话，`agents/duel.py`的`ReActAgent`去跑|
|复盘员|逐题讲评|引用要能在原话里逐字找到|`workflows/episode_review.py`|
|教练|读完一场，提出最多3条新问法|看不到哪一句赢了|`coach/crew.py`的`ReActAgent`|
|排练员|在真实经历过的时刻上，新旧问法各问一句|走面试的同一条链路，不另写一套|`coach/crew.py`|
|核对员|看哪一句照新要求问了|只看要求和两句话，不知道给谁用|`coach/crew.py`|
|考官|两句里挑更合适的，换位各判一次|不知道哪句是新的，看不到教练的理由|`coach/crew.py`|

教练、排练员、核对员、考官四个角色在openJiuwen的`TeamRuntime`上收发消息。每种消息的字段是固定的，多带一个就发不出去，所以谁看不到什么由程序保证，不靠提示词提醒。

单独练的“当场对质”还有审读员、检查员、挑刺员和复核员，分工写在[核心技术方案](technical_solution.md)第3节。

### 3.2 面试的一轮

```mermaid
sequenceDiagram
  participant U as 使用者
  participant B as 后端
  participant W as 工作流服务
  U->>B: 回答，或反问
  B->>B: 认出他在回答、反问还是求助
  B->>B: 算出允许的动作、提示级别、节奏
  B->>B: 从案卷挑材料，记下给了什么
  B->>W: 本轮材料和允许的动作
  W->>W: 校验 → 取材料 → 案卷关卡 → 生成 → 检查
  W-->>B: 一句话、动作、依据
  B->>B: 再查一遍，不合格重写一次，还不行用准备好的问法
  B-->>U: 面试官说的话
```

### 3.3 当场核对

图里那句话来自30轮的那场试用，聊的是公开仓库`invl/retry`的代码，候选人由AI在页面上现场代答，不是真人。用示例项目演示时，说[部署说明](deployment.md)第5节里的那一句。

```mermaid
sequenceDiagram
  participant U as 使用者
  participant B as 后端
  participant A as 检查员
  U->>B: “不传次数的话默认重试三次，对吗？”
  B-->>U: 这句我不凭印象说，真跑一遍再告诉你
  par 面试继续
    B-->>U: 下一问
  and 后台核对
    B->>A: 他的原话和正在聊的函数
    A->>B: 要跑的情形
    B->>B: 在受限的子进程里跑
    B-->>A: 执行记录
    A-->>B: 说法和记录对不对得上
  end
  B->>B: 按执行记录重新裁定
  B-->>U: 找个空当告诉他结果
```

### 3.4 一场结束之后

```mermaid
sequenceDiagram
  participant P as 本人
  participant B as 后端
  participant C as 教练
  participant R as 排练员
  participant K as 核对员
  participant E as 考官
  P->>B: 面完点几下反馈，不点也行
  B->>B: 数出哪种问法他接得住，依据够的才能选
  B->>C: 本场经过、反馈、能选的几条
  C-->>B: 最多3条新问法，指明哪几轮
  B->>B: 取原话、查冲突、查能不能改
  loop 每条最多4个真实时刻
    B->>R: 他当时的一问一答
    R->>K: 新旧问法各问的一句
    K->>E: 打乱顺序的两句
    E-->>B: 换位各判一次的结果
  end
  B->>B: 没变差的，标成“试用中”
  B-->>P: 光看表现猜不准的，先问他一句，点头才用
  Note over P,B: 下一场只试一条，能隔一问用的就隔一问用一次
  B-->>P: 两种问法各自答得怎么样
  P->>B: 留着，或者不要
```

本人直接说出口的要求，例如“一次问短一点”，不走排练，只查有没有碰到不许改的东西，下一场就照做。

## 4. 上下文与记忆

案卷把面试用到的材料都拆成条目，存在后端数据库里。每条有编号、出处、版本、状态和所属项目。

|种类|内容|
|---|---|
|岗位和公司|招聘信息、公司背景，用本人确认过的版本|
|简历、项目|确认过的档案，按项目分开。分工以本人最后一次改动为准，案卷和档案都算|
|项目代码|绑定到具体版本的仓库片段|
|这一场|本场问答、代码题的执行记录、当场核对的结果|
|往期面试|复盘要点、没聊完的话题。默认不带进新的一场，由本人打开|
|关于你|目标、偏好、学到的问法|

|状态|会不会给面试官|
|---|---|
|可用|会，按这一问挑|
|已更正|不会，只用更正后的|
|已撤回|不会。另有一份独立的撤回日志，旧备份恢复后也不会重新出现|
|本场不用、不在范围|不会|
|下一场开始用|面试中途补的材料，这一场不会|

一问的材料和前文最多约4000词元。装得下就全给，装不下就按这一问挑，最近两轮始终是原话。没给的只列目录。每一轮都存一份记录，写明给了什么、没给什么、为什么，页面上能翻。

模型还没回话时，案卷被改过，这次结果就作废重来。

工作流服务里还有一道关：`CasefileGate`是注册到`ContextEngine`的处理器，按编号、状态和额度再核一遍。后端的回执缺了，它只放行必读材料和最近两轮。

## 5. 多模态设计

|方式|做法|状态|
|---|---|---|
|文字|默认|可用，不需要密钥|
|语音|后端转给听写服务，识别到停顿后接话，说到一半可以打断。语音不可用时退回文字|需要百炼密钥|
|视频|画面只在本机显示，默认不录、不上传|可选|
|代码|工作台里写代码、运行、交卷，结果带回面试|可用，不需要密钥|

不从语气和表情推断情绪或性格。

## 6. 接口设计

页面和后端之间是HTTP，下表省略了前缀`/api`。语音用WebSocket，耗时长的任务先返回202，页面再轮询进度。

|接口|作用|
|---|---|
|`POST /studio/upload-resume`|上传简历|
|`POST /studio/dossiers/page`|读一个招聘网页|
|`POST /studio/repositories/{mission_id}/prepare`|读一个公开仓库|
|`POST /studio/interview-plan/{mission_id}`|生成或调整计划|
|`POST /studio/interview-session/{mission_id}/answer`|交一次回答，返回面试官下一句|
|`POST /studio/interview-session/{mission_id}/control`|给点提示、简单一点、难一点、换个方向等|
|`GET /studio/interview-session/{mission_id}/basis`|这一问的依据|
|`GET /interview-checks/{mission_id}/{session_id}`|当场核对的进度和结果|
|`GET /casefile/{mission_id}`，`POST …/choice`、`…/notes`|看案卷，改状态，补一句|
|`GET /approaches`，`POST /approaches/{approach_id}`|看学到的问法，留下、停用、删除|
|`POST /approaches/sessions/{session_id}/feedback`|面完的反馈|
|`GET /studio/report/{mission_id}`|复盘|

后端和工作流服务之间也是HTTP，每次带服务令牌。智能体想跑什么，只能发回一张用一次就作废的凭据，由后端在受限的子进程里跑完再交结果。

## 7. 项目结构

```text
frontend/src/product/         页面
backend/proofpilot/
  api/routers/                接口
  domain/                     规则：计划、节奏、答疑、案卷、问法、核对、清单
  core/                       账号、数据库、配置
services/jiuwen/
  workflows/                  面试每一轮、复盘、回执复核
  agents/                     备课员、核对、审读、还原、听众
  coach/                      教练、排练员、核对员、考官
  context/                    案卷关卡
packages/mindiff/             执行引擎，可以单独使用
integrations/workswarm/       能装进WorkSwarm的模拟面试小组，单独使用
integrations/guess-before-merge/  合并前请你猜一遍的Skill，单独使用
docs/                         文档
```

## 8. openJiuwen框架的使用位置

|位置|能力|
|---|---|
|`services/jiuwen/workflows/runtime.py`|`Runner`、资源管理|
|`services/jiuwen/workflows/graphs.py`|`Workflow`、`LLMComponent`、`ToolComponent`、自定义`WorkflowComponent`|
|`services/jiuwen/workflows/receipt_review.py`|自定义`WorkflowComponent`|
|`services/jiuwen/context/gate.py`|`ContextEngine.register_processor`注册的处理器|
|`services/jiuwen/agents/worker.py`|`ReActAgent`、`LocalFunction`、`AgentRail`、`ModelAnomalyDetectionRail`|
|`services/jiuwen/agents/echo.py`|`Workflow`并行分支和流式输出|
|`services/jiuwen/coach/crew.py`|`ReActAgent`、`TeamRuntime`|
|`services/jiuwen/coach/training.py`|`agent_evolving`的`Trainer`|
|`services/jiuwen/server.py`|`LLMCallEvents`回调，记录每次用量|
|`services/jiuwen/agents/retrieval.py`|按需取证的`ReActAgent`，默认关闭|

每一项承担什么、去掉会差什么，见[生态使用与贡献说明](../ecosystem/ecosystem_report.md)。
