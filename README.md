# ProofPilot 砺知 2.0

**面向 AI 协同开发时代的「可执行证据驱动型」工程能力穿透与自适应认证智能体平台**  
Powered by **openJiuwen** · Licensed under **Apache License 2.0**

> **核心命题**：在 AI 编程工具普及的 Vibe Coding 时代，“简历写了”且“GitHub 代码真存在”已不再等于候选人真正掌握工程能力。ProofPilot 将简历主张、真实源码 AST、反事实故障 Diff 追问、抗污染贝叶斯认证（BORA 3.0）与隔离 Mini-Agent 故障沙盒贯通为单一可验证闭环。

---

## 产品入口

打开Studio后可注册个人账号，之后登录即可继续原有任务。点击“先用示例体验”会创建独立的临时账号，退出、清除浏览器数据或登录到期后无法恢复。升级时旧版共享体验名`demo`停用，其历史记录留在原数据库。多人部署时设置本实例专用的随机`JWT_SECRET_KEY`并妥善保管，本地退出只移除浏览器凭据。

在Studio填写一条项目主张和公开仓库地址。扫描完成后，在报告中打开候选源码的固定提交和行段，核对代码是否支持这句话。报告可下载为Markdown或JSON。相反的主张可能命中同一段实现，证据相关性仍需逐项判断。

仓库未公开或当前实例无法联网时，可以点“我的源码文件”，选择一份UTF-8的Python文件（最大64 KiB）。开始扫描后，文件发送到当前登录的ProofPilot实例。实例在本机解析源码，在任务内保存摘录、文件SHA-256和追问，刷新后仍可核对。源码扫描无需模型；之后提交面试或标杆对照评估时，已配置的模型服务可能收到代码片段和回答。

知道具体输入和预期返回值时，可以单独写一行 `assert add_one(2) == 3`。对于扫描到的完整 Python 普通函数，Studio 可以按摘录中的简单返回表达式代入这个输入，展示实际值、预期值和返回语句的位置。函数依赖外部实现或摘录不足时，报告会标明该样例尚不能核对。

核对源码后，在报告中展开“选择下一项练习”，选一个想练的主题。训练题可以查看提示。完成判分后点“开始本组下一道复测”，会打开同组在本任务中尚未提交的题。报告分别保留训练和复测记录。每道复测题只有首次提交无提示且完成判分时才计入独立成绩，重做答对会保留原来的首次成绩。

在源码追问页选择面试时长。系统按剩余时间调整追问，暂停、延长或结束由用户控制。离线作答会保留原回答，附上参考要点。当代码中的提交与入队语句调换位置时，页面可追问提交失败后，原版和改版各会在队列中留下什么，再按代码顺序核对所选答案。独立复测的成绩另行记录。

## 用SQLite启动独立版

准备Python 3.11或更新版本、uv和Node.js 22。在项目根目录执行以下PowerShell命令。

```powershell
# 1. 安装后端并跑通测试
uv --directory backend sync --locked --extra dev
uv --directory backend run --locked pytest -q

# 2. 安装前端
npm --prefix frontend ci

# 3. 一键启动前后端（后端 8000 / 前端 5175）
.\scripts\dev.ps1
```

打开 http://127.0.0.1:5175 进入Studio。首次下载依赖和获取公开仓库都需要联网。查看示例和启动SQLite无需模型密钥。要使用模型增强功能，请从所用模型服务取得凭据，按根目录的 `.env.example` 配置 `BASE_URL`、`API_KEY` 和 `MODEL`。本机测试请使用独立目录和测试数据。

在Linux或macOS可在两个终端分别执行 `uv --directory backend run --locked uvicorn proofpilot.api.main:app --host 127.0.0.1 --port 8000` 和 `npm --prefix frontend run dev`。若需联调PostgreSQL与openJiuwen服务，仓库另附 `docker-compose.yml`。

---

## 开发评测

### 源码面试中的故障取证

在Studio选择“样例一 · 订单智能体”并开始体检，进入反事实追问，开始面试。在第一道提交与入队顺序题作答。如果本轮还需核对证据，面试官会请你分别预测两版代码在提交失败时的队列结果。选项读反会引出源码定位，两版选相同结果会引出新的故障点，自由解释可以继续澄清。正确预测后，时间充足时会进入工单重试题。提交工单数预测后可展开三种故障条件的对照记录，查看请求键与最终工单数。刷新后可在原场继续。

这段交互使用从源码识别的相邻操作和受控工单模型。工单数反映题设的去重行为。要测是否能预测真人独立解决新题，需另用未见项目和独立评分。

### 本地中文语音面试

需要真实模型评审时，使用根目录的Compose部署并按 `.env.example` 配置百炼同地域密钥。默认模型为 `qwen3.8-flash`。原生分进程开发时，在服务端配置相同的 `JIUWEN_SERVICE_TOKEN`（至少32字符），用 `uv --directory services/jiuwen run --python 3.12 uvicorn server:app --host 127.0.0.1 --port 8091` 启动工作流，并向该进程提供 `BASE_URL`、`API_KEY`、`MODEL`；业务后端设置 `JIUWEN_URL=http://127.0.0.1:8091`。模型回执包含实际模型、SDK版本、引用与用量。

进行中的源码面试可展开语音并开启视频。摄像头发送由用户另行勾选，面试官视频由服务端渲染；音频在浏览器完成识别与朗读。跨网部署可配置 `INTERVIEW_TURN_URL` 和 `INTERVIEW_TURN_SECRET` 对接支持限时凭据的TURN中继。说“上一句改为……”会更新可编辑草稿。选择“用实战验证这轮回答”后可以反复运行代码；“提交实战并回到面试”会把实际测试回执带回同一轮。

在源码追问页展开“语音面试”，选择并试听浏览器提供的本地中文音色，然后点击开始。朗读时可插话，查看或修改听写内容；面试页显示口头提交指令。语音模式只在主动开启后申请麦克风权限。原始音频在当前浏览器识别，提交的回答文字沿用普通答题接口。浏览器需要HTTPS或本机地址、麦克风权限和已安装的中文本地朗读音色。设备不支持时仍可键入回答。

完整Docker前端镜像构建时会下载并校验[Vosk中文小模型](https://alphacephei.com/vosk/models)，首次启动语音时浏览器从本实例读取约42MB模型。源码开发方式先用Python 3.11或更新版本运行以下命令，然后启动开发服务器或重新构建前端：

```shell
python frontend/scripts/prepare_voice.py
```

已有官方`vosk-model-small-cn-0.22.zip`时，源码开发可追加`--archive <本地ZIP路径>`。Docker构建也可复用该文件。将其放入单独的`voice-archive`目录，在仓库根目录执行 `docker build --build-context voice-archive=./voice-archive -t proofpilot-frontend ./frontend`。两种方式都校验固定SHA-256。仅构建文字版可使用前端构建参数`WITH_LOCAL_VOICE=0`。

### 离线基准

`benchmarks/run_all_benchmarks.py`运行离线基准，`benchmarks/run_real_world_eval.py`包含调用外部仓库和模型服务的对照。输出中的模拟考生和开发样例仅适用于相应脚本与配置。普通用户的学习效果和官方参赛资格应分别核验。

## 学习卡来源

发行包附8张经独立审阅的原创学习卡，逐卡列出出处与许可。运行 `python corpus/agent-app-dev/validate.py` 可查看卡片及来源状态。使用范围与可重算的审核记录见[学习卡说明](corpus/agent-app-dev/README.md)。

## 参与贡献

欢迎提交可复现的改进。报告作答反馈问题时，请附可公开的小段源码、题目、匿名回答及预期结果。修改实现后可运行上面的后端测试，再进入 `frontend` 执行 `npm run build` 检查前端。

## 开源协议与第三方声明

自研部分按[Apache License 2.0](LICENSE)发布。上游来源与许可证见[NOTICE](NOTICE)，保留的Yuxi版权及MIT许可全文见[LICENSES/Yuxi-MIT.txt](LICENSES/Yuxi-MIT.txt)。
