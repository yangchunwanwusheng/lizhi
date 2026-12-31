# 生态使用与贡献说明

## 一、生态使用情况

### 1.1 使用的openJiuwen框架能力

产品锁定`openjiuwen==0.1.19.post3`，代码在`services/jiuwen/`。下表的文件路径都从这个目录算起。

作用最明显的一项是`ContextEngine`处理器。留出的40题里，去掉它，命中从39题降到36题：材料中等的那组从20题降到17题，材料多的那组都是19题。12月27日同题复算中，长材料组移除处理器后每问估算输入从3909词元增加至20169词元。

|能力|承担什么|代码|去掉会差什么|
|---|---|---|---|
|`Runner`|每个服务进程一个，启动所有工作流和智能体，结束后释放会话|`workflows/runtime.py`的`WorkflowRuntime`|下面几项都不能运行，只剩按提纲提问|
|`Workflow`、`LLMComponent`、`ToolComponent`|面试每一轮：校验、取材料、案卷关卡、生成、检查|`workflows/graphs.py`的`build_workflow`|不会按回答追问、答疑和给提示|
|`ContextEngine`处理器|材料交给模型前的最后一道关：按编号和状态核对，超过额度的不放。排先后用的是框架自带的`rank_bm25`|`context/gate.py`的`CasefileGate`|只剩后端一道把关：后端照常挑材料，每问的用量也会从约4000词元涨到约2万（什么都不挑、全塞进去是约3.2万）|
|`ReActAgent`、`LocalFunction`|检查员自己挑情形去跑，看过结果再决定要不要继续|`agents/worker.py`、`agents/duel.py`|他说的话没法当场核对|
|`ReActAgent`|还原员写出“你以为的代码”，不合格就改|`agents/belief.py`|只能说错了，指不出错在哪一行|
|`ReActAgent`（教练）|读完一场，提出最多3条新问法，交一条核一条|`coach/crew.py`的`Finder`|每场都用同一种问法|
|`TeamRuntime`|教练、排练员、核对员、考官隔开传消息|`coach/crew.py`的`Crew`|没有固定的字段挡着，哪句是新的就可能漏给考官。我们比较了60对问法，隐藏出处和新要求时新旧各赢17对，说了哪句是新的、新要求是什么以后，新的赢42对、旧的赢7对。教练也可能知道哪句赢了|
|`agent_evolving`的`Trainer`|提出、排练、挑选的循环，加一道准入检查|`coach/training.py`的`AdmittingTrainer`|变差的问法也会拿到下一场去试|
|`AgentRail`、`ModelAnomalyDetectionRail`|限制次数，办完就停；断网、限流后接着做|`agents/worker.py`|可能一直试，断一次就从头来|
|并行分支和流式输出|三位听众同时听、同时转述，谁先说完先显示谁|`agents/echo.py`|只能看保存好的示例|
|自定义`WorkflowComponent`|有了新的执行记录，回头看先前的判断要不要撤回|`workflows/receipt_review.py`|真实结果推翻不了先前的看法|
|`LLMCallEvents`|记录每次请求的用量|`server.py`、`workflows/usage.py`|不知道一场花了多少|
|`ReActAgent`按需取证|追问前自己再挑一段代码来看。默认关闭，本人在场次里勾选才用|`agents/retrieval.py`|只能用事先选好的材料|

备课员、简历整理和写代码时的助手比较简单，各是一两次模型请求，没有用工作流或智能体来编排。

没有用到长期记忆服务和向量检索。一个人的材料不多，按编号、状态和相关程度挑就够了。

### 1.2 接入方式及调用链路

工作流服务是单独的进程，后端通过HTTP调用它，每次带服务令牌。分开是因为框架锁定的依赖和后端不同，也因为智能体不该碰数据库，也不该执行用户代码。

**面试的一轮**

```text
页面 → 后端（算出允许的动作，从案卷挑材料，留下记录）
     → 工作流服务 POST /interview，Runner运行工作流
         Start → validate → retrieve → casefile → generate → check → End
     → 后端（复查动作和引文，保存）→ 页面
```

**当场核对一句话**

```text
后端 → POST /live-claim，挑出能跑的那句
     → 检查员 ReActAgent
         └ 调用工具：发回一次性凭据和情形 → 后端在受限的子进程里真跑 → 结果交回检查员
     → 后端按执行记录重新裁定 → 面试官找个空当说出来
```

**一场之后改面法**

```text
后端数出哪种问法他接得住（本场经过、本人反馈）→ POST /coach
     → Trainer循环：教练从依据够的里挑 → 后端取原话、查冲突
         → 排练员请后端走面试的同一条链路，新旧各问一句（POST /coach/turns）
         → 核对员看有没有真变 → 考官打乱顺序，换位各判一次
         → 准入检查：没变差才留
     → 猜不准的先问本人，其余标成“试用中”→ 下一场试用 → 本人定留不留
```

### 1.3 使用生态能力前后的变化

表中“没有接入”列描述关闭工作流后的功能差别。只有管理材料一行做了单独移除`ContextEngine`处理器的量化对照。面试和换面法的数字来自不同实验，不能用来推算框架本身带来的增益。

|环节|没有接入|接入后|量过的数据|
|---|---|---|---|
|面试的一轮|按提纲逐题念|按回答追问、答疑、带路，追问前检查依据|真实模型，每批同6位模拟候选人。四批反问当场答到28/34、35/43、40/41、34/37，卡住后两轮内答出8/19、6/13、8/16、4/14，节奏匹配4/6、4/6、2/6、4/6。这些是不同版本的实测，未单独测移除框架的影响。[完整结果](../docs/technical_solution.md#91-当前实现范围)|
|管理材料（`ContextEngine`）|去掉处理器，40题命中36题，材料多的那组每问20105词元|40题命中39题，材料多的那组每问3972词元|离线合成，词元按字数估算。题、答案和脚本在仓库的`backend/tests/evals/casefile/`，不用密钥就能重算。代码后来又改过，12月27日用同一组题复算为3909和20169，仍是39题和36题命中。复算不计为新样本|
|核对说法|只能判断面试官准备好的说法|本人说一句，当场跑|30轮的那场试用里，二十多秒后给出结果，1例。真实模型，候选人由AI在页面上现场代答，不是真人|
|换面法|每个人都一样|从面试表现和反馈提出新问法，试用后由本人决定是否留下|6位模拟候选人，同一首场记录分三组。与不学相比，先排练和直接用平均少照顾到3.2和0.1个百分点的偏好，均没达到提高5个百分点的目标。新版“先问本人”没有再做效果对照|

### 1.4 在WorkSwarm里跑通的模拟面试小组

代码在仓库的`integrations/workswarm/`，说明和两份完整记录也在里面。

它单独使用，产品自己不跑在WorkSwarm上。我们把面试官、检查员、复盘员做成了一个能装进WorkSwarm的技能（WorkSwarm是改名后的JiuwenSwarm），组长用它自带的team-leader。面试官看不到代码和评分标准，检查员看不到简历，复盘员看不到姓名和整份代码。每个人能收到什么由脚本里的一张表决定。

2026年12月26日，用真实模型（qwen3.8-flash）在WorkSwarm里跑了8场，每场3问，跑完5场。候选人由模型扮演，材料是合成的，组长中途的进度回话由替身接。边跑边改，所以这不是同一个版本的成功率：

|看什么|结果|
|---|---|
|12月26日的最后一场|24次请求，从第一问到最后一次作答63秒，0.308元。两句关于代码的话都判对。9次进度回复由替身处理，复盘透露了一处答案。此后更新过执行引擎，没有重跑这场|
|没跑完的3场|两场是组长一直没有发起；一场是核对员丢下活去上网，停不下来，我们停掉的|
|回答有没有被改样|WorkSwarm会先让模型转写用户的回答。12月24日那场6次全改了样，要求原样抄进固定字段以后，6场29次一字不差|
|关于代码的话判得对不对|按[8场记录表](../../../integrations/workswarm/records/真实模型.md)逐场合计，完成的5场有12句给了明确判断。其中10句对，2句没有核到却写成对得上。另有2句明确说不准|
|装哪个版本|建议0.2.10。0.2.11也装得上、跑得完，但3场里有2场核对员去上网。12月26日最后一版在0.2.11上只用替身跑过|

113条单元测试在openjiuwen 0.1.22和0.1.23.post1上都通过，自动检查在Windows和Ubuntu上各跑一遍。装进WorkSwarm只在Windows上试过。比单个角色快多少、评分准多少，都没量过。

另外比过一次会不会露答案：一个角色全包，8句里约4句露出答案或关键线索；小组的面试官8句里没有。这是这个技能的上一版、在WorkSwarm之外跑的，真实模型，2个合成案例，人工判断，样本小，不能当成比例。

## 二、生态贡献情况

### 2.1 贡献的生态资产

|名称|类型|状态|能复用在哪|
|---|---|---|---|
|[执行回执复核](https://agentichub.openjiuwen.com/skills/41d35f206ceb4ac382aeceddb9c2c51f)|Skill 1.0.0|已上架|任何“先下判断、后有测试结果”的场景：该撤回、该保留，还是证据不够|
|[规则差异选例](https://agentichub.openjiuwen.com/skills/f60bc99fe859422ebd8d5fe0aa67704b)|Skill 1.0.0|已上架|两种解释都说得通时，找一个能把它们分开的输入|
|[真跑一下](https://github.com/openJiuwen-ai/agent-plugin/pull/28)（`run-and-see`）|插件|第一份已提PR，等评审；第二份等第一份有结果再提|第一份只核对测试报告，**自己不运行代码**：是不是改完才跑的、有没有测试悄悄少了；智能体说跑过却没跑时提醒它。第二份核对一句关于代码的话，会在单独的受限进程里运行那个函数，还没提交|
|模拟面试小组（`mock-interview-swarm`）|多智能体Skill|在仓库`integrations/workswarm/`，没有上架|多角色各看各的材料、用执行结果说话的小组|
|合并前猜一遍（`guess-before-merge`）|Skill|在仓库`integrations/guess-before-merge/`，没有上架|智能体替人写完代码，合并前请他猜几种情况下会怎样，和真实运行对照，指出哪一行和他想的不一样|
|mindiff|Python包|在仓库`packages/mindiff/`，未发布到PyPI|安排情形、真实运行、找出误解，只用标准库|

没有统计过有多少人在用。都是团队原创，Apache-2.0。“真跑一下”通过了JiuwenSwarm 0.2.10的三层校验。

### 2.2 issue和PR

截至2026年12月31日，HEUwings四名成员在下列三个上游仓库共发起44项PR，19项已合并、21项开放、4项关闭未合并。另核实20项由成员发起的Issue。按原始仓库和编号去重，镜像、Issue、已上架技能均不计入PR总数。

|原始作者（AtomGit）|已合并|开放|关闭未合并|合计|
|---|---:|---:|---:|---:|
|yangchunwanwu|10|7|0|17|
|H2O__|5|4|0|9|
|YueHY|1|6|1|8|
|gcw_KbQ6wDTM|3|4|3|10|

发起人在GitHub使用账号yangchunwanwusheng。下列编号可直接打开原始记录。

**agent-core · 39项**

|成员|已合并|开放|关闭未合并|
|---|---|---|---|
|yangchunwanwu|[!4407](https://atomgit.com/openJiuwen/agent-core/merge_requests/4407)、[!4408](https://atomgit.com/openJiuwen/agent-core/merge_requests/4408)、[!4562](https://atomgit.com/openJiuwen/agent-core/merge_requests/4562)、[!4602](https://atomgit.com/openJiuwen/agent-core/merge_requests/4602)、[!4604](https://atomgit.com/openJiuwen/agent-core/merge_requests/4604)、[!4636](https://atomgit.com/openJiuwen/agent-core/merge_requests/4636)、[!4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723)|[!4471](https://atomgit.com/openJiuwen/agent-core/merge_requests/4471)、[!4634](https://atomgit.com/openJiuwen/agent-core/merge_requests/4634)、[!4717](https://atomgit.com/openJiuwen/agent-core/merge_requests/4717)、[!4718](https://atomgit.com/openJiuwen/agent-core/merge_requests/4718)、[!4803](https://atomgit.com/openJiuwen/agent-core/merge_requests/4803)、[!4804](https://atomgit.com/openJiuwen/agent-core/merge_requests/4804)|—|
|H2O__|[!4466](https://atomgit.com/openJiuwen/agent-core/merge_requests/4466)、[!4468](https://atomgit.com/openJiuwen/agent-core/merge_requests/4468)、[!4517](https://atomgit.com/openJiuwen/agent-core/merge_requests/4517)、[!4518](https://atomgit.com/openJiuwen/agent-core/merge_requests/4518)、[!4632](https://atomgit.com/openJiuwen/agent-core/merge_requests/4632)|[!4467](https://atomgit.com/openJiuwen/agent-core/merge_requests/4467)、[!4630](https://atomgit.com/openJiuwen/agent-core/merge_requests/4630)、[!4631](https://atomgit.com/openJiuwen/agent-core/merge_requests/4631)|—|
|YueHY|[!4649](https://atomgit.com/openJiuwen/agent-core/merge_requests/4649)|[!4591](https://atomgit.com/openJiuwen/agent-core/merge_requests/4591)、[!4593](https://atomgit.com/openJiuwen/agent-core/merge_requests/4593)、[!4595](https://atomgit.com/openJiuwen/agent-core/merge_requests/4595)、[!4640](https://atomgit.com/openJiuwen/agent-core/merge_requests/4640)、[!4641](https://atomgit.com/openJiuwen/agent-core/merge_requests/4641)、[!4642](https://atomgit.com/openJiuwen/agent-core/merge_requests/4642)|[!4643](https://atomgit.com/openJiuwen/agent-core/merge_requests/4643)|
|gcw_KbQ6wDTM|[!4771](https://atomgit.com/openJiuwen/agent-core/merge_requests/4771)、[!4775](https://atomgit.com/openJiuwen/agent-core/merge_requests/4775)、[!4782](https://atomgit.com/openJiuwen/agent-core/merge_requests/4782)|[!4776](https://atomgit.com/openJiuwen/agent-core/merge_requests/4776)、[!4784](https://atomgit.com/openJiuwen/agent-core/merge_requests/4784)、[!4785](https://atomgit.com/openJiuwen/agent-core/merge_requests/4785)、[!4786](https://atomgit.com/openJiuwen/agent-core/merge_requests/4786)|[!4774](https://atomgit.com/openJiuwen/agent-core/merge_requests/4774)、[!4777](https://atomgit.com/openJiuwen/agent-core/merge_requests/4777)、[!4783](https://atomgit.com/openJiuwen/agent-core/merge_requests/4783)|

**skillhub · 3项**

|成员|已合并|开放|关闭未合并|
|---|---|---|---|
|yangchunwanwu|[!377](https://atomgit.com/openJiuwen/skillhub/merge_requests/377)、[!378](https://atomgit.com/openJiuwen/skillhub/merge_requests/378)、[!380](https://atomgit.com/openJiuwen/skillhub/merge_requests/380)|—|—|

**agent-plugin · 2项**

|成员|已合并|开放|关闭未合并|
|---|---|---|---|
|yangchunwanwu|—|[#28](https://github.com/openJiuwen-ai/agent-plugin/pull/28)|—|
|H2O__|—|[!27](https://atomgit.com/openJiuwen/agent-plugin/merge_requests/27)|—|

SkillHub的三项CLI修复分别处理打包时混入历史产物、市场压缩包大小提示和升级失败后的版本保留。两项插件仍在评审。“真跑一下”的GitHub #28同步到[AtomGit !26](https://atomgit.com/openJiuwen/agent-plugin/merge_requests/26)，引用来源检查的AtomGit !27同步到[GitHub #29](https://github.com/openJiuwen-ai/agent-plugin/pull/29)，各计一次。

**团队发起的Issue**

|成员|AtomGit agent-core|AtomGit skillhub|GitHub agent-core|
|---|---|---|---|
|yangchunwanwu|[#2710](https://atomgit.com/openJiuwen/agent-core/issues/2710)、[#2760](https://atomgit.com/openJiuwen/agent-core/issues/2760)、[#2814](https://atomgit.com/openJiuwen/agent-core/issues/2814)、[#2840](https://atomgit.com/openJiuwen/agent-core/issues/2840)、[#2951](https://atomgit.com/openJiuwen/agent-core/issues/2951)|[#327](https://atomgit.com/openJiuwen/skillhub/issues/327)、[#331](https://atomgit.com/openJiuwen/skillhub/issues/331)|[#4255](https://github.com/openJiuwen-ai/agent-core/issues/4255)、[#4257](https://github.com/openJiuwen-ai/agent-core/issues/4257)、[#4258](https://github.com/openJiuwen-ai/agent-core/issues/4258)、[#4275](https://github.com/openJiuwen-ai/agent-core/issues/4275)|
|H2O__|[#2756](https://atomgit.com/openJiuwen/agent-core/issues/2756)、[#2758](https://atomgit.com/openJiuwen/agent-core/issues/2758)、[#2759](https://atomgit.com/openJiuwen/agent-core/issues/2759)、[#2789](https://atomgit.com/openJiuwen/agent-core/issues/2789)、[#2790](https://atomgit.com/openJiuwen/agent-core/issues/2790)、[#2866](https://atomgit.com/openJiuwen/agent-core/issues/2866)、[#2867](https://atomgit.com/openJiuwen/agent-core/issues/2867)、[#2868](https://atomgit.com/openJiuwen/agent-core/issues/2868)|—|—|
|YueHY|[#2874](https://atomgit.com/openJiuwen/agent-core/issues/2874)|—|—|

GitHub #4275、#4258、#4257、#4255分别对应AtomGit #2901、#2895、#2894、#2893。同步账号创建的副本不重复计数。Issue和PR可能指向同一问题。

以[训练更新准入 !4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723)为例，团队为Trainer增加了可选的更新准入检查。上游develop已合并，应用锁定的0.1.19.post3尚未包含该变更，砺知通过AdmittingTrainer子类完成同类检查。

#### agent-core修复示例

下表列出yangchunwanwu在agent-core提交的13项，已计入上方团队清单。

**已合并进develop分支，7项：**

|PR|修之前会怎样|改了什么|合并日期|
|---|---|---|---|
|[#4407](https://atomgit.com/openJiuwen/agent-core/merge_requests/4407)|只装基础包时，工作流跑完了，释放资源却报缺少观测组件|真正导出轨迹时才加载可选依赖|12月14日|
|[#4408](https://atomgit.com/openJiuwen/agent-core/merge_requests/4408)|调用工具时明确传空列表，会报错，或者被悄悄换成默认值|保留明确传入的空列表和空字典|12月14日|
|[#4562](https://atomgit.com/openJiuwen/agent-core/merge_requests/4562)|同一份REST参数，用字典定义能通过，用Pydantic模型定义就报错|两种定义走同一套读取|12月18日|
|[#4602](https://atomgit.com/openJiuwen/agent-core/merge_requests/4602)|参数设了别名时，请求发到错的地址，路径和查询的值可能互换|分派前还原成输入时的参数名|12月19日|
|[#4604](https://atomgit.com/openJiuwen/agent-core/merge_requests/4604)|图里一个节点被取消，同一批的其他节点还在写，检查点也缺失|取消并等同批任务退出，保存检查点|12月19日|
|[#4636](https://atomgit.com/openJiuwen/agent-core/merge_requests/4636)|技能说明文件带BOM，或者描述里有三个连字符，就读不出来|按独立的分隔行识别文件头|12月22日|
|[#4723](https://atomgit.com/openJiuwen/agent-core/merge_requests/4723)|训练器会用上每一次更新，可能交回比起点还差的智能体|可以加一道准入检查，只保留通过检验的版本。yangzequ在评审中指出直接写回的更新没有被检查到，据此改过|12月24日|

**已提交，等评审，6项：**

|PR|修之前会怎样|改了什么|提交日期|
|---|---|---|---|
|[#4471](https://atomgit.com/openJiuwen/agent-core/merge_requests/4471)|用表单关开关、把次数设成0，服务端收到的是空内容|`false`和数字`0`不再丢失|12月14日|
|[#4634](https://atomgit.com/openJiuwen/agent-core/merge_requests/4634)|一个节点异常退出后，同一批里慢的节点还会继续写入|先收拢同一批任务再抛出。线索来自alan_cheng和仓库的自动评审在!4604里的意见|12月20日|
|[#4717](https://atomgit.com/openJiuwen/agent-core/merge_requests/4717)|工作流超时的报错里，名字显示成`<missing:workflow>`|写明是哪个工作流|12月23日|
|[#4718](https://atomgit.com/openJiuwen/agent-core/merge_requests/4718)|代码执行超时或取消后，它派生的子进程还在跑|连子进程一起结束。12月24日按维护者的意见，把由宿主启动的那条路也管上了|12月23日|
|[#4803](https://atomgit.com/openJiuwen/agent-core/merge_requests/4803)|从真实会话里提取的运行轨迹总是空的，训练器拿不到记录|补上读取方法，训练器自建的会话里保留输入和输出|12月24日|
|[#4804](https://atomgit.com/openJiuwen/agent-core/merge_requests/4804)|敏感模式默认开着，调用模型的日志仍会写入对话原文|成功、失败、超时三处日志都省略对话内容|12月24日|

### 2.3 使用说明与调用示例

下面的命令都从仓库根目录开始，不需要模型密钥。

**执行回执复核。** 你先说“这个测试过不了”，后来它过了，该不该收回这句话？

```shell
uv --directory services/jiuwen sync --locked
cd services/jiuwen/receipt-review/hub
uv run --project ../.. python -X utf8 -B scripts/review.py references/prior.json --junit references/example.xml
```

返回`"change": "retract"`，意思是收回。产品里，面试官对运行结果下过的判断，也用同一个节点复核。

**规则差异选例。** 需求写“超过100元免运费”，代码在“满100元”时就免了，找出那笔能看出差别的订单。

```shell
cd services/jiuwen/rule-contrast/hub
python -B scripts/select_input.py references/shipping.json
```

返回`{"status": "proposal", "input": 100}`。

**mindiff。** 猜一个函数在几种情况下会怎样，再看真实结果。

```shell
uvx --from ./packages/mindiff mindiff --lang zh packages/mindiff/src/mindiff/corpus/call_with_retry.py::call_with_retry
```
