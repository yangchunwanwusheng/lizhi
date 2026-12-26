# 快速开始

## 需要什么

- [uv](https://docs.astral.sh/uv/)。它会自己下载对的Python版本，不用另装Python。
- Node.js 22或更新，用来构建页面。
- 不需要Docker，不需要数据库，不需要密钥。

第一次启动要下载依赖，几分钟，看网速。2026年12月24、25、26日在Windows电脑上照这份说明从干净目录各装了一次，216到238秒打开页面。三次电脑里都已经有这两个版本的Python，没有算下载它们的时间；26日那次安装包大多也有缓存。装好的目录约1.3GB。

## 启动

Windows，在PowerShell里：

```powershell
git clone https://github.com/yangchunwanwusheng/lizhi.git
cd lizhi
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

Linux和macOS：

```bash
git clone https://github.com/yangchunwanwusheng/lizhi.git
cd lizhi
uv --directory backend sync --locked --python 3.13
uv --directory services/jiuwen sync --locked --python 3.12
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python scripts/studio.py
```

看到网址后打开 http://127.0.0.1:18962/ 。按Ctrl+C停止。再次启动约15秒，没有变化的部分不会重装。

更新到新版本：先`git pull`。Windows再运行一次`start.ps1`，变了的部分它自己补；Linux和macOS把上面从`uv`开始的几条重新跑一遍。

端口被占时换两个空闲的再启动：

```powershell
$env:STUDIO_PORT='29000'; $env:STUDIO_WORKFLOW_PORT='29001'
```

## 第一次点哪里

想先看接上模型以后什么样，点“看一场完整的面试”。那是录下来的一整场，旁边写着面试官每一步为什么这样做，后面接着复盘，再接着照新问法面的第二场。候选人和项目是虚构的，他的话由AI照事先写好的要点代答，不是真人；面试官的话当场生成，没有脚本，两边的话一个字没改。

他说“只要请求出错，它都会重试三次”，面试官当场把代码跑了一遍，其实只试了一次。这一遍你也能亲手跑：在那句话下面点“不信？自己再跑一遍”，或者往下翻到复盘。跑的是同一段代码，不用模型，换成“每次都超时”再点一次，就看得到差别。

首页左边有三张卡片，不用登录，不用上传任何东西：

|点这个|会看到什么|用模型吗|
|---|---|---|
|60秒猜一段代码|押几道“这时会怎样”，答完指出你在哪一行想错了|不用|
|听面试官说错一句|面试官说五句关于代码的话，有真有假，看你会不会跟着点头|不用|
|听别人怎么转述你|三位AI听众听完一段项目介绍后各自怎么转述|没接模型时放一份录好的，页面上写明|

再点“用示例项目体验”。先看到备好的材料和这场的安排，点“开始面试”，可以走一场文字面试，包括代码题和复盘。没接模型时用准备好的提纲提问，页面会标出来。

想用自己的代码，在“脑内代码”里粘贴一个Python函数，或者上传一个`.py`文件。同样不用模型。

## 接上模型

有了模型，才有这些：会追问、答疑、带路的面试，面完以后学会换问法，用自己的话跟代码对质，让AI听众现场听你讲。

把`.env.example`复制成`.env`，填三项，重新启动：

```text
BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
API_KEY=你的密钥
MODEL=qwen3.8-flash
```

换别家兼容OpenAI接口的服务，只用改这三项。我们平时用阿里云百炼，别的服务没有逐个试过。

面试官要解释、提示、换方向时用的型号，和复盘用的型号，可以在`STUDIO_PROBE_MODEL`和`STUDIO_REVIEW_MODEL`里另填。留空时，接百炼的用`qwen3.7-plus-2026-05-26`，接别家的沿用`MODEL`。请求经你自己的网关转给百炼的，再把`DASHSCOPE_URL`填成网关地址，砺知才认得出对面是百炼。

要语音面试，再填`DASHSCOPE_API_KEY`。它可以和`API_KEY`是同一把百炼密钥。

费用由你的账号承担，面试的花费项目不设上限，先在供应商那里设好。`.env`不要提交到Git。

打开 http://127.0.0.1:18962/api/system/ready 可以看接上了没有：`llm_configured`为`true`表示读到了模型配置，`workflow_state`为`ready`表示工作流已经启动。

## 你的数据在哪

默认在`data/proofpilot.db`，一个SQLite文件。体验账号没有密码，退出后找不回来，想留住记录就注册一个，注册信息也只存在这个文件里。

接上模型后，材料片段、你的回答和执行结果会发给你配置的那个模型服务。没接模型时，除了你主动粘贴的网址，不会往外发东西。

## 用Docker

```bash
docker compose up -d --wait
```

打开 http://127.0.0.1:5175/ 。这样会起四个容器：网页、后端、工作流和PostgreSQL。国内下载慢、端口被占、给别人用，都见[部署](deployment.md)。

停止用`docker compose down`，数据还在。加`-v`会连数据一起删。
