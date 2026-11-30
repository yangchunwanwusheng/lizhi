# ProofPilot 砺知 2.0

**面向 AI 协同开发时代的「可执行证据驱动型」工程能力穿透与自适应认证智能体平台**  
Powered by **openJiuwen** · Licensed under **Apache License 2.0**

> **核心命题**：在 AI 编程工具普及的 Vibe Coding 时代，“简历写了”且“GitHub 代码真存在”已不再等于候选人真正掌握工程能力。ProofPilot 将简历主张、真实源码 AST、反事实故障 Diff 追问、抗污染贝叶斯认证（BORA 3.0）与隔离 Mini-Agent 故障沙盒贯通为单一可验证闭环。

---

## 产品入口

打开Studio后可注册个人账号，之后登录即可继续原有任务。点击“先用示例体验”会创建独立的临时账号，退出、清除浏览器数据或登录到期后无法恢复。升级时旧版共享体验名`demo`停用，其历史记录留在原数据库。多人部署时设置本实例专用的随机`JWT_SECRET_KEY`并妥善保管，本地退出只移除浏览器凭据。

在Studio填写一条项目主张和公开仓库地址。扫描完成后，在报告中打开候选源码的固定提交和行段，核对代码是否支持这句话。报告可下载为Markdown或JSON。相反的主张可能命中同一段实现，证据相关性仍需逐项判断。任务中的训练与独立复测可另行查看。

知道具体输入和预期返回值时，可以单独写一行 `assert add_one(2) == 3`。对于扫描到的完整 Python 普通函数，Studio 可以按摘录中的简单返回表达式代入这个输入，展示实际值、预期值和返回语句的位置。函数依赖外部实现或摘录不足时，报告会标明该样例尚不能核对。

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

`benchmarks/run_all_benchmarks.py`运行离线基准，`benchmarks/run_real_world_eval.py`包含调用外部仓库和模型服务的对照。输出中的模拟考生和开发样例仅适用于相应脚本与配置。普通用户的学习效果和官方参赛资格应分别核验。

## 开源协议与第三方声明

自研部分按[Apache License 2.0](LICENSE)发布。上游来源与许可证见[NOTICE](NOTICE)，保留的Yuxi版权及MIT许可全文见[LICENSES/Yuxi-MIT.txt](LICENSES/Yuxi-MIT.txt)。
