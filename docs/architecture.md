# 架构

```mermaid
flowchart LR
  page["页面<br/>Vue 3"] -->|HTTP和流式事件| api["后端<br/>FastAPI"]
  api --> db[("SQLite或<br/>PostgreSQL")]
  api --> box["受限执行<br/>子进程，可换成容器"]
  box --- engine["mindiff<br/>出题、执行、记账"]
  api -->|只在本机，带令牌| flow["工作流服务<br/>openJiuwen"]
  flow --> llm["你配置的模型"]
  flow -.->|要跑的情形| api
```

## 三个进程各管什么

|目录|是什么|管什么|
|---|---|---|
|`frontend/`|Vue 3、TypeScript、Vite|页面。现在的产品在`src/product/`，`src/components/`属于[旧版工作区](legacy-workspace.md)|
|`backend/proofpilot/`|FastAPI、SQLAlchemy，Python 3.13|账号、材料、判定、保存、执行用户代码。`api/routers/`是接口，`domain/`是规则|
|`services/jiuwen/`|openJiuwen，Python 3.12|调模型。面试的每一轮、改面法小组、对质的几个角色、三位听众都在这里|
|`packages/mindiff/`|只用标准库的Python包|改代码、跑代码、推断你想的是哪一版。后端和工作流服务都用它|
|`integrations/workswarm/`|能装进WorkSwarm的技能|模拟面试小组，单独使用，产品运行时不依赖它。用法和量过什么见[它的说明](../integrations/workswarm/README.md)|
|`integrations/guess-before-merge/`|给智能体用的Skill|合并代码前请人猜几种情况，再和真实运行对照，单独使用。见[它的说明](../integrations/guess-before-merge/README.md)|

后端和工作流服务用两套虚拟环境，因为`openjiuwen==0.1.19.post3`要求的依赖和后端不同。两套不能合并。

为什么锁在`0.1.19.post3`：节点输入输出的真实形状是在这个版本上一项一项测出来的，写成了`services/jiuwen/tests/contract/`里的合同测试。升级要先让这些测试在新版本上通过。

## 主线在哪几个文件

|做什么|后端`domain/`|工作流服务|
|---|---|---|
|一轮对话|`interview_dialogue.py`、`live_dialogue.py`|`workflows/graphs.py`|
|答疑和提示|`guide.py`|同上，动作由后端给定|
|节奏和重排|`tempo.py`、`interview_plan.py`|—|
|上下文|`casefile.py`、`live_context.py`|`context/`|
|备课：先写好各环节的第一问|`prep.py`|`agents/prep.py`|
|改面法、试用|`approach.py`、`approach_rules.py`、`approach_study.py`、`tryout.py`|`coach/`|
|面试中当场核对|`live_check.py`|`agents/spot.py`，再用下一行的检查员|
|当场对质|`duel.py`|`agents/duel.py`、`readers.py`、`worker.py`|
|还原你以为的代码|`beliefs.py`|`agents/belief.py`|
|脑内代码、你走之后、清单|`mind.py`、`echo.py`、`gaps.py`|`agents/plain.py`、`agents/echo.py`|

每一块怎么工作见[它怎么工作](how-it-works.md)。

## 说一句话的完整路程

以“当场对质 · 我来说”为例：

1. 页面把话发给`POST /api/duel/boards/{board_id}/claims`，立刻收到202，之后轮询进度。刷新页面不影响。
2. 后端保存这句话，把它连同已经跑过的情形交给工作流服务的`POST /duel`。
3. 工作流服务把话拆成能单独核对的几句，几个角色开始工作。要做实验时，发回一张凭据和想跑的输入。
4. 后端执行这段代码，把结果交回`POST /duel/labs/{ticket}`。凭据只能用一次。
5. 每核完一句，后端就按执行记录重新裁定并保存，页面先看到这一句。

面试的一轮见[面试间怎么决定下一句](live-interview.md)。

## 改动时不能破的规矩

- **事实由后端定。** 归属、材料版本、授权、次数、撤回都由后端判断。模型说“已运行”不算，有执行记录才算。
- **材料跟着项目和版本走。** 同名项目不合并，示例材料不混进个人档案。你更正了分工或撤回了材料，还在路上的旧结果必须作废。
- **练习和独立复验分开。** 看过提示或示范之后做对的，不能算独立通过。
- **提出的人不验收。** 新问法由教练提出，考官不知道哪句是新的，程序只挡住变坏的，留不留由本人定。
- **引文要找得到。** 模型给出的每句引文，都要在原话或执行记录里逐字找到，找不到就丢掉。
- **工作流服务不执行用户代码。** 要跑什么都交给后端。后端默认在受限的子进程里跑，限制语法、步数和时间，不是隔离边界；给多人用要[换成一次性容器](deployment.md#2-换掉执行用户代码的方式)。
- **不接模型也能用。** 新功能要说清没有模型时会怎样，页面不能把录好的内容说成现场的。

## 数据

默认是`data/proofpilot.db`一个SQLite文件，配了`DATABASE_URL`就用PostgreSQL。启动时自动建表。

登录密钥在`data/session.key`，第一次启动时生成。删掉它，体验账号的记录就打不开了。
