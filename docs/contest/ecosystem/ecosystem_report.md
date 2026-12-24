# 生态使用与贡献说明

## 一、生态使用

### 1.1 用了哪些能力

产品锁定`openjiuwen==0.1.19.post3`，代码在`services/jiuwen/`。

|能力|用在哪条链路|代码|去掉会差什么|
|---|---|---|---|
|`Runner`|每个服务进程一个，启动所有工作流和智能体，结束后释放会话|`workflows/runtime.py`的`WorkflowRuntime`|下面几项都不能运行，只剩按提纲提问|
|`Workflow`、`LLMComponent`、`ToolComponent`|面试每一轮：核对请求→读材料→生成→检查引用|`workflows/graphs.py`的`build_workflow`|不会按回答追问、答疑和给提示|
|并行分支和流式输出|三位听众同时听、同时转述，谁先说完先显示谁|`agents/echo.py`的`graph`|只能看录好的例子|
|`ReActAgent`、`LocalFunction`|检查员自己挑情形去跑，看过结果再决定要不要继续|`agents/worker.py`、`agents/duel.py`|本人的说法没法当场核对|
|`ReActAgent`|还原员写出“你以为的代码”，不合格就改|`agents/belief.py`|只能说错了，指不出错在哪一行|
|`AgentRail`|限制次数，办完就停；断网、限流后接着做|`agents/worker.py`的`Budget`和`ModelAnomalyDetectionRail`|可能一直试，断一次就从头来|
|自定义`WorkflowComponent`|有了新的执行记录，回头看先前的判断要不要撤回|`workflows/receipt_review.py`|真实结果推翻不了先前的看法|
|`LLMCallEvents`|记录每次请求的用量|`server.py`、`usage.py`|不知道一场花了多少|
|`ReActAgent`按需读材料|追问前自己再挑一段代码来看。默认关闭，本人在场次里勾选才用|`agents/retrieval.py`|只能用事先选好的材料|
|`ReActAgent`（教练）|读完一场，提出最多三条新问法|`coach/`|每场都用同一种问法|
|团队运行时|教练、排练、考官之间传消息，各自只看到该看的|`coach/`|提的人会知道谁在挑，挑的人会知道哪句是新的|
|`agent_evolving`的Trainer|提出、试、挑选的循环，加一道准入检查|`coach/`|新问法不经比较就上岗|
|`ContextEngine`自定义处理器|角色上下文的最后一道检查：超量的裁掉、撤回的不放行、长的先摘要|`context/`|材料一多只能截断，撤回只剩后端一道把关|

简历整理和写代码时的助手比较简单，由后端直接调模型，没有经过openJiuwen。

### 1.2 接入与调用链路

**面试的一轮**

```text
页面 → 后端（算出允许的动作，从案卷挑材料）
     → 工作流服务 Runner.run_workflow
         Start → validate → retrieve → generate → check → End
     → 后端（复查动作和引文，保存）→ 页面
```

**核对一句话**

```text
后端 → 审读员各自读代码 → 检查员 Runner.run_agent
         └ 调工具run_case：发回一次性凭据 → 后端沙箱真跑 → 结果交回检查员
     → 复核员只看原话和执行记录 → 后端重新核对记录后下结论
```

**一场之后的学习**

```text
后端（本场经过、本人反馈）→ 教练提建议 → 后端查依据和冲突
     → 排练：真实时刻，新旧各一句 → 考官：打乱顺序，换位各判一次
     → 后端按规则决定用不用 → 下一场开场时冻结使用
```

SDK跑在单独的进程里，因为它锁定的依赖和后端不同，也因为智能体不该拿到数据库和沙箱。

### 1.3 接入前后有什么变化

|环节|没有接入时|接入后|数据|
|---|---|---|---|
|面试的一轮|按提纲逐题念|按回答追问、答疑、带路|当场答到比例：待填|
|核对说法|只能判断面试官准备好的说法|本人说一句，当场跑|说错被发现的比例：待填|
|中途断网|从头开始|从断开的那一步接着做|待填|
|选择问法|每个人都一样|按每场的反馈更换，先赢过旧的才用|和真实偏好一致的比例：待填|
|管理材料|截断|按角色和状态挑选|用量和全塞相比：待填|

“没有接入时”指同一版产品关掉工作流服务后的表现，不是另一个产品。

## 二、生态贡献

### 2.1 贡献的资产

|名称|类型|状态|作用|
|---|---|---|---|
|[执行回执复核](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f)|Skill 1.0.0|已上架|拿一次测试结果去核对先前的判断：该撤回、该保留，还是证据不够|
|[规则差异选例](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b)|Skill 1.0.0|已上架|两种解释都说得通时，找一个能把它们分开的输入|
|真跑一下（`run-and-see`）|插件|进行中|把“先猜再跑”“改完对账”放进编码工具里|
|面试小组|多智能体Skill|进行中|教练、排练、考官隔离协作的可复用版本|
|[mindiff](https://atomgit.com/yangchunwanwu/proofpilot-jiuwen/tree/main/packages/mindiff)|Python包|在仓库里，未发布到PyPI|安排情形、真实运行、找出误解，只用标准库|

### 2.2 issue和PR

提给[openJiuwen/agent-core](https://atomgit.com/openJiuwen/agent-core)，状态截至2026年12月24日12时：

|PR|修之前会怎样|改了什么|状态|
|---|---|---|---|
|[#4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723)|训练器会应用每一次更新，可能交回比起点分数更低的智能体|可以加一道准入检查，只保留通过检验的版本。yangzequ在评审中指出直接写回的更新没有被检查到，据此改过|已合并到develop|
|[#4471](https://atomgit.com/openJiuwen/agent-core/merge_requests/4471)|用表单关开关、把次数设成0，服务端收到的是空内容|`false`和数字`0`不再丢失|等评审|
|[#4717](https://atomgit.com/openJiuwen/agent-core/merge_requests/4717)|工作流超时的报错里，名字显示成`<missing:workflow>`|写明是哪个工作流|等评审|
|[#4634](https://atomgit.com/openJiuwen/agent-core/merge_requests/4634)|一个节点异常退出后，同一批里慢的节点还会继续写入|先收拢同一批任务再抛出。线索来自alan_cheng和仓库的自动评审在!4604里的意见|等评审|
|[#4718](https://atomgit.com/openJiuwen/agent-core/merge_requests/4718)|代码执行超时或取消后，它派生的子进程还在跑|连子进程一起结束|等评审|

对应的issue：#2901（对应#4723）、#2760（#4471）、#2895（#4717）、#2822（#4634）、#2893（#4718）。

#4723合并在开发分支，产品锁定的发布版还没有它。产品里用一个Trainer的子类先做同样的检查，等带有它的版本发布后换回框架自带的。

### 2.3 使用说明与示例

下面的命令都在仓库根目录开始，不需要模型密钥。

**执行回执复核**：你先说“这个测试过不了”，后来它过了，该不该收回这句话？

```shell
uv --directory services/jiuwen sync --locked
cd services/jiuwen/receipt-review/hub
uv run --project ../.. python -X utf8 -B scripts/review.py references/prior.json --junit references/example.xml
```

返回`"change": "retract"`，意思是收回。产品里，面试官对运行结果下过的判断，也用同一个节点复核。

**规则差异选例**：需求写“超过100元免运费”，代码在“满100元”时就免了，找出那笔能看出差别的订单。

```shell
cd services/jiuwen/rule-contrast/hub
python -B scripts/select_input.py references/shipping.json
```

返回`{"status": "proposal", "input": 100}`。

**mindiff**：猜一个函数在几种情况下会怎样，再看真实结果。

```shell
uvx --from ./packages/mindiff mindiff --lang zh packages/mindiff/src/mindiff/corpus/call_with_retry.py::call_with_retry
```

**没有用到的能力**：长期记忆服务有接口但默认不启用；没有使用框架的向量检索，材料量小，按编号和相关程度直接挑就够了。
