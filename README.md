# 砺知 ProofPilot

用自己的项目准备技术面试。把简历、项目代码和意向岗位放到同一份档案里，先讲清自己的判断，再用代码验证，最后对照原话重练。

## Windows快速开始

准备Git、uv和Node.js 22。在仓库根目录运行下列命令，首次安装需要联网。

```powershell
powershell -File .\scripts\start.ps1
```

打开[砺知](http://127.0.0.1:18962/)。依赖已安装且前端已构建时，可以直接运行 `backend\.venv\Scripts\python.exe scripts\studio.py`。这个入口只监听本机。默认数据库在 `data/proofpilot.db`。使用独立启动配置时以 `DATABASE_URL` 为准。

没有密钥也可以点「用示例项目体验」，走完文字练习、代码判题和复盘。页面会标出本地提纲。启用在线追问需要另外配置模型。工作流首次启动时可以先准备材料。

## 第一次练习

1. **建立档案**。上传PDF、DOCX、TXT、Markdown，或粘贴公开HTTPS链接。仓库支持GitHub、AtomGit、GitCode和Gitee。已识别的招聘要求与项目分开存放。普通网页可手动指定用途。需要登录或依赖动态渲染的页面可能读不到，可粘贴关键段落。
2. **核对个人分工**。检查项目名称、职责、技术栈、结果和原文。把队友负责的部分单独标出来。选中一条招聘要求作为重点。保存后可复用档案到其他投递，岗位要求和面试记录分开保留。
3. **决定怎么练**。3分钟项目快问适合练一个判断。15分钟可单独练技术一面、技术二面或HR。完整面试支持30、40、45、60分钟。点「调整环节」可增删、排序和改时长。选实战后仍可以在场内选择继续口述。
4. **进入面试**。文字、语音和视频共用同一份场次记录。语音或视频模式下，可在「设备与声音」试听三轮面试官，或在本机检查设备。面试时可打断、修正转写、暂停、切换文字。语音断开时未确认片段不会自动拼入重说的内容。
5. **用代码核对判断**。调试当前输入时不填期望只显示运行结果。可以运行全部公开样例，再做含隐藏检查的完整试判。正式提交后才写入本题结果。Vibe Coding允许先看差异，再应用或撤销，复盘会分别标明提供与应用的方案数。题目建议时间到后由本人决定是否交卷。
6. **带着证据复盘**。按环节或关键词找到原答，检查判题结果和更正，保存文字或口述重答。已完成场次的有效口头问题还可单独加练3分钟，结束后并排回看两次回答。独立复测使用尚未提交的题，已获得帮助的练习单独保留。候选人反问与作答分开统计，未能从岗位资料核实的细节可从「待向招聘方确认」回看。导出本场会附带可勾选的清单。

想核对自己的函数，可上传一份不超过64KiB的UTF-8 Python文件，在文件顶层或「给这份Python代码加样例」中提供同一独立函数的1至4个简单返回值断言。例如 `assert retry(599) == True`。若检查条件适用，源码环节可以先选预测，再确认运行。判题只运行冻结的目标函数，不加载项目的其他语句。核对结论只覆盖该版本和这些样例。

体验身份退出或登录过期后无法找回。需要长期保留时请注册，已开始体验也能为当前身份注册。登录已有账号不会合并两份记录。

## 云服务、隐私和部署边界

将[环境变量示例](.env.example)复制为根目录私有的 `.env` 并按需填写。请勿提交密钥或个人资料。

| 能力 | 需要的配置 | 服务接收的内容 |
| --- | --- | --- |
| 在线面试与反馈 | `BASE_URL`、`API_KEY`、`MODEL`，本机入口自动启动openJiuwen | 已确认的岗位和经历、相关代码片段、本场问答、真实执行回执 |
| 云整理与编码助手 | 同一文本模型配置，由用户选择使用 | 材料摘录，或当前函数、可见用例和失败摘要 |
| 实时转写与播报 | `DASHSCOPE_API_KEY`，使用已开通对应模型的百炼地域 | 经同意采集的麦克风声音、固定技术词表，以及面试官问题。试听只发送固定示例 |

默认听写和播报分别为 `qwen-audio-3.1-asr-flash-streaming` 和 `qwen-audio-3.1-tts-flash`。语音输入采样率16kHz，面试官音频以24kHz播放。可显式设置 `STUDIO_ASR_MODEL` 为 `qwen3-asr-flash-realtime` 或 `fun-asr-realtime`，也可设置 `STUDIO_TTS_MODEL=cosyvoice-v3-flash`。短句慢请求保护 `STUDIO_TTS_RESCUE=1` 会在首段超时后向同一服务多发至多一次合成请求，可能产生额外费用。默认关闭。按[供应商价目](https://help.aliyun.com/zh/model-studio/model-pricing)计费，项目不会替账号设置云账单上限。

上传文件由当前实例解析并保存。常见电话和邮箱会在整理正文时过滤，仍应自行检查简历、网页和代码中的隐私内容。主面试间的摄像头画面只在本机使用，默认不录制。用户另行开启的临时录像在刷新后清空。出现问题可在「更多」标记时刻、下载不含正文的通话时序。

本机子进程判题仅供个人在可信环境中练习。共享或公网部署需要单独的执行隔离、身份与配额控制。选择Docker判题时若隔离环境不可用，服务拒绝执行，不会改到宿主机运行。未配置 `JWT_SECRET_KEY` 时服务进程使用临时随机密钥，重启后需重新登录。

## 运行与验证

Linux和macOS可依次安装依赖、构建前端并启动同源服务。

```bash
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python scripts/studio.py
```

开发时可单独运行Vite和FastAPI，或使用[四服务Compose](docker-compose.yml)联调PostgreSQL、openJiuwen与Nginx。默认访问[Compose前端](http://127.0.0.1:5175/)。默认入口的云语音无需下载旧工作区的可选本地模型。只构建主入口可以将 `WITH_LOCAL_VOICE` 和 `WITH_LOCAL_OBSERVATIONS` 都设为0。

```bash
uv --directory backend run --locked --extra dev pytest -q
uv --directory services/jiuwen run --locked pytest -q
npm --prefix frontend run build
```

在 `frontend` 目录执行 `node --test tests/*.test.mjs`。浏览器回归使用单独的离线测试实例，先设置 `PRODUCT_URL`，再执行 `node tests/product.mjs`、`node tests/product-review.mjs`、`node tests/product-voice.mjs` 或 `npm run test:workbench`。详见[产品验证说明](docs/产品验证.md)。

其他选项包括[源码与验证工具](docs/源码与验证工具.md)，可从账号菜单进入。兼容入口与主面试间的录制、语音模型及配置不同。

### 离线基准

`benchmarks/run_all_benchmarks.py`运行离线基准，`benchmarks/run_real_world_eval.py`包含调用外部仓库和模型服务的对照。输出中的模拟考生和开发样例仅适用于相应脚本与配置。普通用户的学习效果和官方参赛资格应分别核验。

## 学习卡来源

发行包附8张经独立审阅的原创学习卡，逐卡列出出处与许可。运行 `python corpus/agent-app-dev/validate.py` 可查看卡片及来源状态。使用范围与可重算的审核记录见[学习卡说明](corpus/agent-app-dev/README.md)。

## 参与贡献

欢迎提交可复现的改进。报告作答反馈问题时，请附可公开的小段源码、题目、匿名回答及预期结果。修改实现后可运行上面的后端测试，再进入 `frontend` 执行 `npm run build` 检查前端。

## 开源协议与第三方声明

自研部分按[Apache License 2.0](LICENSE)发布。上游来源与许可证见[NOTICE](NOTICE)，保留的Yuxi版权及MIT许可全文见[LICENSES/Yuxi-MIT.txt](LICENSES/Yuxi-MIT.txt)。
