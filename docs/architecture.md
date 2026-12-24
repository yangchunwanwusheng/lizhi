# 架构

```mermaid
flowchart LR
  page["页面<br/>Vue 3"] -->|HTTP和流式事件| api["后端<br/>FastAPI"]
  api --> db[("SQLite或<br/>PostgreSQL")]
  api --> box["沙箱<br/>独立进程或容器"]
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
|`services/jiuwen/`|openJiuwen，Python 3.12|调模型。面试的每一轮、对质的几个角色、三位听众都在这里|
|`packages/mindiff/`|只用标准库的Python包|改代码、跑代码、推断你想的是哪一版。后端和工作流服务都用它|

后端和工作流服务用两套虚拟环境，因为`openjiuwen==0.1.19.post3`要求的依赖和后端不同。两套不能合并。

## 说一句话的完整路程

以“当场对质 · 我来说”为例：

1. 页面把话发给`POST /api/duel/boards/{board_id}/claims`，立刻收到202，之后轮询进度。刷新页面不影响。
2. 后端保存这句话，把它连同已经跑过的情形交给工作流服务的`POST /duel`。
3. 工作流服务把话拆成能单独核对的几句，几个角色开始工作。要做实验时，发回一张凭据和想跑的输入。
4. 后端在沙箱里执行，把结果交回`POST /duel/labs/{ticket}`。凭据只能用一次。
5. 每核完一句，后端就按执行记录重新裁定并保存，页面先看到这一句。

面试的一轮见[面试间怎么决定下一句](live-interview.md)。

## 改动时不能破的规矩

- **事实由后端定。** 归属、材料版本、授权、次数、撤回都由后端判断。模型说“已运行”不算，有执行记录才算。
- **材料跟着项目和版本走。** 同名项目不合并，示例材料不混进个人档案。你更正了分工或撤回了材料，还在路上的旧结果必须作废。
- **练习和独立复验分开。** 看过提示或示范之后做对的，不能算独立通过。
- **引文要找得到。** 模型给出的每句引文，都要在原话或执行记录里逐字找到，找不到就丢掉。
- **工作流服务不执行用户代码。** 它没有沙箱，要跑什么都交给后端。
- **不接模型也能用。** 新功能要说清没有模型时会怎样，页面不能把录好的内容说成现场的。

## 数据

默认是`data/proofpilot.db`一个SQLite文件，配了`DATABASE_URL`就用PostgreSQL。启动时自动建表。

登录密钥在`data/session.key`，第一次启动时生成。删掉它，体验账号的记录就打不开了。
