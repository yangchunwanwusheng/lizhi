# 系统架构设计

## 1. 设计目标

|目标|怎么保证|
|---|---|
|像一位好面试官，不像题库|能答疑、能给台阶、能调节奏，每一步都由规则限定范围|
|每句话有出处|追问、提示和学到的问法，都能指到本人原话、一份材料或一次真实运行|
|提出的人不验收|教练提、考官挑、程序定，三方互相看不到不该看的|
|本人说了算|记忆和问法看得见、改得了、停得掉，撤回之后不再使用|
|事实不靠模型|归属、授权、次数、执行结果都由后端裁定|
|没有模型也能用|每项功能都有不接模型时的走法，页面不把录好的说成现场的|

## 2. 总体架构

### 2.1 架构图

```mermaid
flowchart TB
  user["使用者"] --> page["页面 Vue 3"]
  page -->|HTTP、流式事件、WebSocket| api

  subgraph backend["后端 FastAPI：事实和规则"]
    api["接口、账号、授权"]
    plan["计划和重排"]
    case["案卷：条目、出处、版本、状态"]
    rule["允许的动作、答疑与提示级别、节奏"]
    way["问法：准入、冻结、停用"]
    box["沙箱：执行用户代码"]
  end

  subgraph flow["工作流服务 openJiuwen：说话和判断"]
    turn["面试官<br/>Workflow"]
    ctx["最后一道上下文检查<br/>ContextEngine"]
    coach["教练 ReActAgent"]
    exam["考官"]
    check["检查员 ReActAgent"]
    echo["三位听众 Workflow"]
  end

  api --> plan & case & way
  case --> rule --> turn
  ctx --- turn
  way --> coach -->|团队消息| exam
  check -->|想跑的情形| box
  api --> db[("SQLite或PostgreSQL")]
  flow --> llm["模型服务"]
```

### 2.2 分层说明

|层|技术|负责|不负责|
|---|---|---|---|
|页面|Vue 3、TypeScript、Vite|材料、计划、面试间、工作台、复盘|不判断对错，不保存密钥|
|后端|FastAPI、SQLAlchemy，Python 3.13（镜像里是3.12）|账号、材料、授权、计划、允许的动作、保存、裁定|不直接编排智能体|
|工作流服务|`openjiuwen==0.1.19.post3`，Python 3.12|所有智能体和工作流|不执行用户代码，不写业务数据库|
|执行引擎|mindiff，只用Python标准库|安排情形、换替身、运行、比较|不调模型|
|数据|本机用SQLite，Docker用PostgreSQL 16|—|—|

后端和工作流服务分开，有两个原因：框架锁定的依赖和后端不同；智能体进程拿不到数据库和沙箱，出错时影响有限。

## 3. 多Agent协作流程

### 3.1 Agent分工

|角色|做什么|看得到|看不到|怎么实现|
|---|---|---|---|---|
|备课员|排计划，环节结束时重排|案卷目录、问法、剩余时间|回答的评分|后端规则加工作流|
|面试官|提问、答疑、带路、接话|本轮案卷、允许的动作|标准答案、复盘评语|Workflow|
|检查员|安排情形去真跑|这句话、代码|谁说的、面试官想听什么|ReActAgent加工具|
|复盘员|逐题讲评|本场原答、执行记录|新问法的草稿|Workflow|
|教练|提出下一场可以换的问法|本场经过、本人反馈|考官的判断|ReActAgent|
|考官|同一时刻两种问法挑一种|本人原话和反馈、打乱名字的两句|哪句是新的、教练的理由|每对换位各判一次|
|案卷管家|决定每个角色看到什么|全部条目和状态|—|后端规则加ContextEngine处理器|

### 一轮面试

```mermaid
sequenceDiagram
  participant U as 使用者
  participant B as 后端
  participant W as 工作流服务
  U->>B: 回答，或反问
  B->>B: 算出允许的动作、提示级别、节奏
  B->>B: 从案卷挑材料，记下给了什么
  B->>W: 本轮材料和允许的动作
  W->>W: 核对请求 → 读材料 → 生成 → 检查引用
  W-->>B: 一句话、动作、依据
  B->>B: 再查一遍，不合格重写一次，还不行用准备好的问法
  B-->>U: 面试官说的话
```

### 一场结束之后

```mermaid
sequenceDiagram
  participant B as 后端
  participant C as 教练
  participant R as 排练
  participant E as 考官
  B->>C: 本场经过和本人反馈
  C-->>B: 最多三条建议，附原话
  B->>B: 查依据、查冲突、查范围
  B->>R: 本人经历过的几个时刻
  R->>E: 新旧两句，打乱顺序
  E-->>B: 每对换位各判一次
  B->>B: 胜出三分之二且不碰禁令，才用在下一场
```

## 4. 上下文与记忆

|记忆|内容|存在哪|怎么失效|
|---|---|---|---|
|档案|简历、项目、分工、岗位、公司|后端数据库，按项目和版本|本人更正后，旧版本不再给任何角色|
|现场|本场问答、执行记录、当场核对的结果|后端数据库|场次删除时一并删除|
|往期|复盘要点、错位清单、没聊完的|后端数据库|来源删除或撤回时一起失效|
|画像|目标、偏好、学到的问法|后端数据库，每条带依据|本人停用、删除，或连续两场变差自动停用|

每轮先放必须的（本轮问答、本题材料、分工限制），再按相关程度放可选的，剩下的只给目录。工作流服务里，ContextEngine的自定义处理器再检查一次：超过上限的按优先级裁，已撤回的不放行，长的经过先摘要、原文留着能找回。

撤回的材料另记一份独立的日志，旧备份恢复之后也不会重新出现。

## 5. 多模态设计

|方式|做法|状态|
|---|---|---|
|文字|默认|可用，不需要密钥|
|语音|浏览器采集，后端转给听写服务，识别到停顿后接话；说到一半可以打断。先用文字提问，语音不可用时自动退回文字|需要百炼密钥|
|视频|画面只在本机显示，默认不录、不上传|可选|
|代码|工作台里写代码、运行、交卷，结果带回面试|可用，不需要密钥|

不从语气、表情推断情绪或性格。

## 6. 接口设计

页面和后端之间是HTTP，前缀`/api`；对质和转述用轮询或流式事件；语音用WebSocket。

|接口|作用|
|---|---|
|`POST /studio/upload-resume`|上传简历|
|`POST /studio/dossiers/page`|读一个招聘网页|
|`POST /studio/repositories/{mission_id}/prepare`|读一个公开仓库|
|`POST /studio/interview-plan/{mission_id}`|生成或调整计划|
|`POST /studio/interview-session/{mission_id}/answer`|交一次回答，返回面试官下一句|
|`POST /studio/interview-session/{mission_id}/control`|暂停、给点提示、简单一点、难一点等|
|`GET /studio/interview-session/{mission_id}/basis`|这一问的依据|
|`GET /casefile/{mission_id}`，`POST …/choice`、`…/notes`|看案卷，改、停用、补一句|
|`GET /approaches`，`POST /approaches/{id}`|看学到的问法，开关、删除|
|`POST /approaches/sessions/{session_id}/feedback`|面完的反馈|
|`GET /studio/report/{mission_id}`|复盘|

后端和工作流服务之间也是HTTP，只在内部网络开放，每次带服务令牌。用户的代码不经过工作流服务执行：检查员想跑什么，发回一张只能用一次的凭据，由后端在沙箱里跑完再交结果。

## 7. 项目结构

```text
frontend/src/product/         页面
backend/proofpilot/
  api/routers/                接口
  domain/                     规则：计划、节奏、答疑、案卷、问法、对质、清单
  core/                       账号、数据库、配置
services/jiuwen/
  workflows/                  面试每一轮、复盘、回执复核
  agents/                     检查员、审读员、还原员、听众
  coach/                      教练、排练、考官
  context/                    上下文处理器
packages/mindiff/             执行引擎，可单独使用
docs/                         文档
```

## 8. openJiuwen框架的使用位置

|位置|能力|
|---|---|
|`services/jiuwen/workflows/runtime.py`|`Runner`、`resource_mgr`|
|`services/jiuwen/workflows/graphs.py`|`Workflow`、`LLMComponent`、`ToolComponent`、自定义`WorkflowComponent`|
|`services/jiuwen/workflows/receipt_review.py`|自定义`WorkflowComponent`|
|`services/jiuwen/agents/worker.py`|`ReActAgent`、`LocalFunction`、`AgentRail`、`ModelAnomalyDetectionRail`|
|`services/jiuwen/agents/retrieval.py`|按需取证的`ReActAgent`，默认关闭|
|`services/jiuwen/agents/echo.py`|`Workflow`并行分支和流式输出|
|`services/jiuwen/coach/`|`ReActAgent`、团队运行时、`agent_evolving`的Trainer|
|`services/jiuwen/context/`|`ContextEngine`自定义处理器|
|`services/jiuwen/server.py`|`LLMCallEvents`回调，记录每次用量|

每一项承担什么、去掉会差什么，见`ecosystem/ecosystem_report.md`。
