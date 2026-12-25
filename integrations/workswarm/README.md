# 模拟面试小组

陪你完整面一场技术面试：一问一答，你说的关于代码的话会真的跑一遍，面完按原题逐问评，每一分都附你的原话。

它是一个能装进WorkSwarm的技能（mock-interview-swarm）。组长是WorkSwarm自带的team-leader，成员由编排脚本派出。

## 先看一眼

先装好[uv](https://docs.astral.sh/uv/)，在这个目录里运行一条命令就能看完整流程。第一次要下载openjiuwen，之后不联网，不花钱：

```powershell
uv run --no-project --python 3.12 --prerelease=allow --with "openjiuwen[observability]==0.1.22" python try_offline.py
```

只装`openjiuwen`、不带`[observability]`会报`No module named 'opentelemetry.exporter'`。装过WorkSwarm的话已经带上了，直接`python try_offline.py`就行。

编排脚本是真的，代码也真的会跑。面试官、检查员、复盘员和候选人是写好台词的替身，不代表真实模型的水平。

## 装进WorkSwarm

WorkSwarm就是改名后的JiuwenSwarm，PyPI包名是`workswarm`，命令和导入名还是`jiuwenswarm`。我们用的是workswarm 0.2.10、openjiuwen 0.1.22、Python 3.12、Windows 11。

Linux上只在GitHub的Ubuntu机器里跑通了测试（只装openjiuwen，用替身），没有真的装进WorkSwarm跑过。其他组合没有试过。

```powershell
uv venv host --python 3.12
uv pip install --python host --prerelease=allow workswarm==0.2.10
```

然后在一个隔离的实例里跑一场，脚本会起实例、装技能、面完、存记录、再关掉：

```powershell
host\Scripts\python run_in_workswarm.py --data D:\t\ws --out 记录
```

这样跑用的是替身，不花钱。想用真实模型，先把密钥放进一个环境变量，再加三个参数。三个角色和候选人都会由模型来扮，例子里一场3问，用qwen3.8-flash约0.32元：

```powershell
host\Scripts\python run_in_workswarm.py --data D:\t\ws2 --out 记录2 --base 模型地址 --model 模型名 --key-env 环境变量名
```

已经在用WorkSwarm的话，在技能页导入`mock-interview-swarm`目录，对组长说“用模拟面试小组陪我面一场”，再给岗位要求、简历和要聊的代码。

容易踩的坑：

- 它依赖几个预发布包（例如openjiuwen-computeruse 0.1.0b1），不加`--prerelease=allow`装不上。
- 配置里的`enable_swarmflow`默认是关的，要改成`true`，否则组长没有编排工具。`run_in_workswarm.py`会改隔离实例里的那一份，顺便关掉用不着的子助手，每次请求能少带约一成说明。
- 机器只有3核或更少时，WorkSwarm一次只放一个成员干活（默认是核数减2，最少1），面试官会等核对，下一问来得慢。把配置里`swarmflow_concurrency`下面的`agents_per_run`从`null`改成`4`就不等了。这个改法是照配置说明写的，没有在WorkSwarm里试过。
- 数据目录要短。目录太深时，Windows会因为路径过长装不上部分自带技能（WinError 3），这个技能不受影响。
- 端口写在环境变量里不生效，被占用时它自己换，要从启动日志里读。
- 启动要40到100秒，其间连接可能没有回应。
- 本机开了代理时，要把127.0.0.1放进`NO_PROXY`。
- 组长每收到一次进度都会请求一次模型，每次约10万字符，真实模型那场有14次。`run_in_workswarm.py`让替身来接，在自己的WorkSwarm里用就躲不开，按同样的单价算，一场要再加约0.5元。用之前先看好余额。
- 组长有时只说要开始，并没有真的运行。再说一句“现在就运行”就行。`run_in_workswarm.py`会自动催一次。
- 用户每答一次，WorkSwarm会先请模型转写一遍再交给脚本。不管它的话，回答会被改坏：真实模型那场6次全改了，有一次只剩“The”。现在要求照抄进固定的字段，同一个模型再试4句，一字不差。换了模型，先看记录里“一字不差的有几次”。

## 为什么这样分工

|成员|只做一件事|看不到|
|---|---|---|
|面试官|提问、答疑、卡住时给个方向|代码、评分标准、核对结论|
|检查员|把关于代码的话翻成条件，交给脚本去跑|简历、评分标准|
|复盘员|面完按原题逐问评|姓名、简历、整份代码和项目说明|
|候选人|就是用户本人|除了面试官说的话和最后的建议，都看不到|

脚本、角色说明和两份记录里，检查员写作“核对员”，是同一个角色。

- **面试官手里没有答案，就说不漏。** 他能看到的内容由脚本里的一张表决定，不靠提示词提醒。
- **对不对由运行结果说了算。** 检查员只写条件，写了结论也不采用。条件里的次数必须是候选人说过的，他没提到的参数按默认值算，免得照着代码改他的话，或者拿他没说过的用法反驳他。代码由自带的执行部分在单独的受限进程里跑，限制时间、内存和输出，但不是隔离边界，来路不明的代码不要放。跑不成就写说不准。
- **核对不耽误面试。** 问完一问，核对就在旁边开始，面试官接着问。结果回来以后，对不上的原话会在下一次提问时交给他，只给原话，不说对错。

### 量过的和没量过的

|问题|结果|怎么量的|
|---|---|---|
|每个成员收到不该看的内容了吗|没有|真的WorkSwarm，离线替身，逐个检查发给模型的完整请求，见`records/离线替身.md`|
|面试官要等核对吗|4核以上不等，3核及以下默认会等|真的WorkSwarm，离线替身，检查员每次故意慢8秒。第1问还没核对完，后两问都已经问出去了。另有测试|
|一个角色全包会说漏答案吗|8句里约4句露出答案或关键线索，小组的面试官8句里没有|这个技能的上一版，在WorkSwarm之外跑的。真实模型，2个合成案例，人工判断，样本小|
|一个角色全包会顺着自己打分吗|没看出来|同上|
|真实模型在WorkSwarm里能跑完一场吗|能，3问、核对、复盘、再练一次和报告都有，31次请求，0.319元。**但那场的回答在转写时被改坏了，分数不能用**|候选人由模型扮，组长的进度回话和转交报告是替身接的，见`records/真实模型.md`|
|回答会被改坏的毛病修好了吗|4句一字不差|真的WorkSwarm，只有转写用真实模型|
|改完以后，真实模型在WorkSwarm里重新跑过一整场吗|**没有**。只在WorkSwarm外面用真实模型跑过2场|同上|
|比单个角色快多少、评分准多少|没量过| |

真实模型的样本很小，只能说明有这种现象，不能当成比例。

## 查一场面试

```powershell
host\Scripts\python audit.py 记录\metadata.json 记录\requests.jsonl 谁收到了什么.md
```

它会列出组长派了谁、各自几点开始几点结束、收到的全文和交回的内容，再核对回执、找不该出现的内容、查有没有人自己去翻文件。

它也会比对候选人说的话和记录里的话，一个字不一样就报出来。

脚本管得住发给每个成员的内容，管不住WorkSwarm给成员自带的读文件工具。我们在要求里写明不要翻文件，并在事后检查，存下来的两场都没有用过。

## 测试

不用装WorkSwarm，建一个干净的环境就能跑：

```powershell
uv venv test --python 3.12
uv pip install --python test --prerelease=allow "openjiuwen[observability]==0.1.22" pytest
test\Scripts\python -m pytest -q tests
```

99条，3到5分钟，不联网。

## 目录

- `mock-interview-swarm/`：技能本身
- `example.json`：合成的例子，人名和代码都是编的
- `try_offline.py`、`run_in_workswarm.py`、`audit.py`：看流程、真跑一场、查记录
- `substitute.py`、`substitute_model.py`：离线替身
- `make_roles.py`：改了脚本里的角色要求以后，重新生成`roles/*.md`
- `sync_engine.py`：从“真跑一下”插件（run-and-see）带进执行部分，来源写在`run_and_see_core/FROM.json`
- `records/`：两场的完整记录，一场用真实模型，一场用替身，材料都是合成的
