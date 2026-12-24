# 第三方依赖声明

这份文件由`scripts/third_party.py`从锁文件和已安装的包生成，不要手改，改脚本后重跑。

## 代码占比

下面的开源库都在安装时下载，仓库里没有它们的源码。真正放进仓库的第三方代码只有几个文件：

|部分|非空行|其中第三方|占比|
|---|---|---|---|
|测试和评测|61725|0|0.00%|
|后端|44106|266|0.60%|
|页面|37688|1|0.00%|
|脚本和其他|13069|0|0.00%|
|执行引擎|10774|0|0.00%|
|工作流服务|7003|0|0.00%|
|**合计，不算测试和评测**|**112640**|**267**|**0.24%**|

有一份第三方文件是压缩过的，一行就是整份代码，按行数会显得太少。按字节算，第三方占0.41%。

|第三方文件|来源|非空行|字节|
|---|---|---|---|
|`backend/proofpilot/core/datetime.py`|Yuxi · MIT|38|1682|
|`backend/proofpilot/core/errors.py`|Yuxi · MIT|32|1367|
|`backend/proofpilot/core/jobs.py`|Yuxi · MIT|196|9869|
|`frontend/public/interviewer/headworklet.js`|HeadAudio · MIT|1|13015|

`visemes.bin`是数据，不计入代码行数。`jobs.py`只有任务记录表的定义来自Yuxi，这里整份计入。

统计的是Git里跟踪的源码文件，含注释，不含锁文件、图片和文档。

## 直接使用的开源库

### 后端

|名称|版本|许可证|作用|
|---|---|---|---|
|[aiortc](https://pypi.org/project/aiortc/1.17.2/)|1.17.2|BSD-3-Clause|公司侧面试的音视频连接|
|[aiosqlite](https://pypi.org/project/aiosqlite/0.22.1/)|0.22.1|MIT License|读写SQLite|
|[asyncpg](https://pypi.org/project/asyncpg/0.32.0/)|0.32.0|Apache-2.0|读写PostgreSQL|
|[av](https://pypi.org/project/av/18.1.1/)|18.1.1|BSD-3-Clause|音视频编解码|
|[av](https://pypi.org/project/av/19.0.2/)|19.0.2|BSD-3-Clause|音视频编解码|
|[beautifulsoup4](https://pypi.org/project/beautifulsoup4/4.15.0/)|4.15.0|MIT License|从招聘网页里取正文|
|[fastapi](https://pypi.org/project/fastapi/0.165.0/)|0.165.0|MIT|HTTP接口|
|[httpx](https://pypi.org/project/httpx/0.28.1/)|0.28.1|BSD License|后端调工作流服务、读公开仓库和网页|
|[numpy](https://pypi.org/project/numpy/2.4.6/)|2.4.6|BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0|可选：本机语音合成|
|[numpy](https://pypi.org/project/numpy/2.5.5/)|2.5.5|BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0|可选：本机语音合成|
|[pillow](https://pypi.org/project/pillow/13.0.0/)|13.0.0|MIT-CMU|处理图片|
|[pydantic](https://pypi.org/project/pydantic/2.14.4/)|2.14.4|MIT|校验请求和模型输出|
|[pyjwt](https://pypi.org/project/pyjwt/2.15.1/)|2.15.1|MIT|登录令牌|
|[pypdf](https://pypi.org/project/pypdf/7.1.1/)|7.1.1|BSD-3-Clause|读PDF简历|
|[pytest](https://pypi.org/project/pytest/9.2.0/)|9.2.0|MIT|测试|
|[pytest-asyncio](https://pypi.org/project/pytest-asyncio/1.5.0/)|1.5.0|Apache-2.0|测试|
|[python-docx](https://pypi.org/project/python-docx/1.2.0/)|1.2.0|MIT License|读Word简历|
|[python-dotenv](https://pypi.org/project/python-dotenv/1.2.4/)|1.2.4|BSD-3-Clause|读.env配置|
|[python-multipart](https://pypi.org/project/python-multipart/0.0.34/)|0.0.34|Apache-2.0|接收上传的文件|
|[pywin32](https://pypi.org/project/pywin32/312/)|312|Python Software Foundation License|Windows上的系统朗读|
|[ruff](https://pypi.org/project/ruff/0.17.6/)|0.17.6|MIT|代码检查|
|[scikit-learn](https://pypi.org/project/scikit-learn/1.9.1/)|1.9.1|BSD-3-Clause|挑练习题时算文字相似度|
|[sherpa-onnx](https://pypi.org/project/sherpa-onnx/2.0.4/)|2.0.4|Apache-2.0|可选：本机语音合成|
|[sqlalchemy](https://pypi.org/project/sqlalchemy/2.1.9/)|2.1.9|MIT|数据库访问|
|[tzdata](https://pypi.org/project/tzdata/2026.6/)|2026.6|Apache-2.0|时区数据|
|[uvicorn](https://pypi.org/project/uvicorn/0.54.0/)|0.54.0|BSD-3-Clause|运行HTTP服务|
|[websockets](https://pypi.org/project/websockets/17.4/)|17.4|BSD-3-Clause|连接语音服务|

### 工作流服务

|名称|版本|许可证|作用|
|---|---|---|---|
|[fastapi](https://pypi.org/project/fastapi/0.162.0/)|0.162.0|MIT|HTTP接口|
|[openjiuwen](https://pypi.org/project/openjiuwen/0.1.19.post3/)|0.1.19.post3|Apache-2.0|智能体框架：工作流、智能体、护栏、上下文|
|[pytest](https://pypi.org/project/pytest/9.2.0/)|9.2.0|MIT|测试|
|[python-dotenv](https://pypi.org/project/python-dotenv/1.2.4/)|1.2.4|BSD-3-Clause|读.env配置|
|[ruff](https://pypi.org/project/ruff/0.17.3/)|0.17.3|MIT|代码检查|
|[uvicorn](https://pypi.org/project/uvicorn/0.54.0/)|0.54.0|BSD-3-Clause|运行HTTP服务|

### 执行引擎

|名称|版本|许可证|作用|
|---|---|---|---|
|[pytest](https://pypi.org/project/pytest/9.2.0/)|9.2.0|MIT|测试|
|[ruff](https://pypi.org/project/ruff/0.17.8/)|0.17.8|MIT|代码检查|

### 页面

|名称|版本|许可证|作用|
|---|---|---|---|
|[@mediapipe/tasks-vision](https://www.npmjs.com/package/@mediapipe/tasks-vision/v/1.4.0)|1.4.0|Apache-2.0|可选：在浏览器里看镜头前的姿态，画面不上传|
|[@tailwindcss/vite](https://www.npmjs.com/package/@tailwindcss/vite/v/4.3.5)|4.3.5|MIT|样式构建|
|[@types/three](https://www.npmjs.com/package/@types/three/v/0.187.0)|0.187.0|MIT|类型声明|
|[@vitejs/plugin-vue](https://www.npmjs.com/package/@vitejs/plugin-vue/v/5.2.4)|5.2.4|MIT|页面构建|
|[lucide-vue-next](https://www.npmjs.com/package/lucide-vue-next/v/0.469.0)|0.469.0|ISC|图标|
|[onnxruntime-web](https://www.npmjs.com/package/onnxruntime-web/v/1.31.1)|1.31.1|MIT|旧版工作区：浏览器里判断附和声|
|[pinyin-pro](https://www.npmjs.com/package/pinyin-pro/v/3.29.5)|3.29.5|MIT|按读音纠正听错的术语|
|[playwright](https://www.npmjs.com/package/playwright/v/1.66.0)|1.66.0|Apache-2.0|浏览器测试|
|[tailwindcss](https://www.npmjs.com/package/tailwindcss/v/4.3.5)|4.3.5|MIT|样式|
|[three](https://www.npmjs.com/package/three/v/0.187.0)|0.187.0|MIT|面试官形象|
|[typescript](https://www.npmjs.com/package/typescript/v/5.9.3)|5.9.3|Apache-2.0|类型检查|
|[vite](https://www.npmjs.com/package/vite/v/6.4.6)|6.4.6|MIT|页面构建|
|[vosk-browser](https://www.npmjs.com/package/vosk-browser/v/0.0.8)|0.0.8|Apache-2.0|旧版工作区：浏览器里的本机听写|
|[vue](https://www.npmjs.com/package/vue/v/3.5.46)|3.5.46|MIT|页面框架|
|[vue-tsc](https://www.npmjs.com/package/vue-tsc/v/2.2.12)|2.2.12|MIT|类型检查|

## 模型和在线服务

都不随仓库分发，按各自服务条款使用。换成别的兼容服务也能跑。

|名称和版本|来源|许可|作用|
|---|---|---|---|
|qwen3.8-flash|[阿里云百炼](https://bailian.console.aliyun.com/)|服务条款|默认的对话模型|
|qwen3.7-plus-2026-05-26|阿里云百炼|服务条款|专业追问和逐题讲评，可以留空|
|qwen-audio-3.1-asr-flash-streaming|阿里云百炼|服务条款|可选：听写|
|qwen-audio-3.1-tts-flash|阿里云百炼|服务条款|可选：面试官说话|
|Tavily搜索|[tavily.com](https://tavily.com/)|服务条款|可选：招聘网页读不出来时联网搜索，默认关闭|

## 单独下载的模型文件

不在仓库里，构建时下载，下载不到就跳过。

|名称和版本|来源|许可证|作用|
|---|---|---|---|
|Vosk中文小模型0.22|[alphacephei.com](https://alphacephei.com/vosk/models)|Apache-2.0|旧版工作区的本机听写|
|Face Landmarker、Pose Landmarker Lite|[MediaPipe](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker)|见各自的模型卡|可选的镜头观察|
|backchannel-detector FP32|[Hugging Face](https://huggingface.co/pipecat-ai/backchannel-detector)|模型卡写BSD-2-Clause|旧版工作区判断附和声，要自己下载|

## 基础镜像

|名称和版本|来源|作用|
|---|---|---|
|python:3.12-slim、python:3.12-alpine|Docker Hub官方镜像|后端、工作流服务、构建|
|node:22-alpine|Docker Hub官方镜像|构建页面|
|nginx:1.27-alpine|Docker Hub官方镜像|提供页面|
|postgres:16-alpine|Docker Hub官方镜像|数据库|

## 内容和素材

- 学习卡参考了FastAPI文档（MIT）、OWASP Cheat Sheet（CC BY-SA 4.0）、OpenTelemetry文档（CC BY 4.0）和OpenAI两个开源仓库（MIT）。其中四张改编自OWASP，按CC BY-SA 4.0发布，其余代码和内容仍是Apache-2.0。逐张的出处和改动在`corpus/agent-app-dev/SOURCES.md`。
- 复盘评测的记录里各引用了一个函数：[invl/retry](https://github.com/invl/retry)的`__retry_internal`（Apache-2.0，Copyright 2014 invl）和[jpvanhal/inflection](https://github.com/jpvanhal/inflection)的`_irregular`（MIT，Copyright (C) 2012-2020 Janne Vanhala），后端测试里有改写过的小样。许可原文在`LICENSES/`。这两个库不是依赖。
- frontend/public/lychee-glass.webp由砺知项目团队进行视觉创意设计，使用OpenAI Image Generation辅助生成，并转换为透明背景WebP格式。
- frontend/public/lizhi.svg为砺知项目定制设计的SVG矢量品牌标志，采用AI辅助编程绘制。

## 间接依赖

上面这些库自己带来的，仓库里没有直接用到。

<details><summary>共353个，点开看</summary>

|名称|版本|许可证|用在|
|---|---|---|---|
|[@babel/helper-string-parser](https://www.npmjs.com/package/@babel/helper-string-parser/v/7.29.15)|7.29.15|MIT|页面|
|[@babel/helper-validator-identifier](https://www.npmjs.com/package/@babel/helper-validator-identifier/v/7.29.7)|7.29.7|MIT|页面|
|[@babel/parser](https://www.npmjs.com/package/@babel/parser/v/7.29.15)|7.29.15|MIT|页面|
|[@babel/types](https://www.npmjs.com/package/@babel/types/v/7.29.15)|7.29.15|MIT|页面|
|[@dimforge/rapier3d-compat](https://www.npmjs.com/package/@dimforge/rapier3d-compat/v/0.12.0)|0.12.0|Apache-2.0|页面|
|[@emnapi/core](https://www.npmjs.com/package/@emnapi/core/v/1.11.3)|1.11.3|MIT|页面|
|[@emnapi/runtime](https://www.npmjs.com/package/@emnapi/runtime/v/1.11.3)|1.11.3|MIT|页面|
|[@emnapi/wasi-threads](https://www.npmjs.com/package/@emnapi/wasi-threads/v/1.2.3)|1.2.3|MIT|页面|
|[@esbuild/aix-ppc64](https://www.npmjs.com/package/@esbuild/aix-ppc64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/android-arm](https://www.npmjs.com/package/@esbuild/android-arm/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/android-arm64](https://www.npmjs.com/package/@esbuild/android-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/android-x64](https://www.npmjs.com/package/@esbuild/android-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/darwin-arm64](https://www.npmjs.com/package/@esbuild/darwin-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/darwin-x64](https://www.npmjs.com/package/@esbuild/darwin-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/freebsd-arm64](https://www.npmjs.com/package/@esbuild/freebsd-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/freebsd-x64](https://www.npmjs.com/package/@esbuild/freebsd-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-arm](https://www.npmjs.com/package/@esbuild/linux-arm/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-arm64](https://www.npmjs.com/package/@esbuild/linux-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-ia32](https://www.npmjs.com/package/@esbuild/linux-ia32/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-loong64](https://www.npmjs.com/package/@esbuild/linux-loong64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-mips64el](https://www.npmjs.com/package/@esbuild/linux-mips64el/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-ppc64](https://www.npmjs.com/package/@esbuild/linux-ppc64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-riscv64](https://www.npmjs.com/package/@esbuild/linux-riscv64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-s390x](https://www.npmjs.com/package/@esbuild/linux-s390x/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/linux-x64](https://www.npmjs.com/package/@esbuild/linux-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/netbsd-arm64](https://www.npmjs.com/package/@esbuild/netbsd-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/netbsd-x64](https://www.npmjs.com/package/@esbuild/netbsd-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/openbsd-arm64](https://www.npmjs.com/package/@esbuild/openbsd-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/openbsd-x64](https://www.npmjs.com/package/@esbuild/openbsd-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/openharmony-arm64](https://www.npmjs.com/package/@esbuild/openharmony-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/sunos-x64](https://www.npmjs.com/package/@esbuild/sunos-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/win32-arm64](https://www.npmjs.com/package/@esbuild/win32-arm64/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/win32-ia32](https://www.npmjs.com/package/@esbuild/win32-ia32/v/0.25.12)|0.25.12|MIT|页面|
|[@esbuild/win32-x64](https://www.npmjs.com/package/@esbuild/win32-x64/v/0.25.12)|0.25.12|MIT|页面|
|[@jridgewell/gen-mapping](https://www.npmjs.com/package/@jridgewell/gen-mapping/v/0.3.13)|0.3.13|MIT|页面|
|[@jridgewell/remapping](https://www.npmjs.com/package/@jridgewell/remapping/v/2.3.5)|2.3.5|MIT|页面|
|[@jridgewell/resolve-uri](https://www.npmjs.com/package/@jridgewell/resolve-uri/v/3.1.3)|3.1.3|MIT|页面|
|[@jridgewell/sourcemap-codec](https://www.npmjs.com/package/@jridgewell/sourcemap-codec/v/1.6.0)|1.6.0|MIT|页面|
|[@jridgewell/trace-mapping](https://www.npmjs.com/package/@jridgewell/trace-mapping/v/0.3.31)|0.3.31|MIT|页面|
|[@napi-rs/wasm-runtime](https://www.npmjs.com/package/@napi-rs/wasm-runtime/v/1.2.2)|1.2.2|MIT|页面|
|[@protobufjs/aspromise](https://www.npmjs.com/package/@protobufjs/aspromise/v/1.1.2)|1.1.2|BSD-3-Clause|页面|
|[@protobufjs/base64](https://www.npmjs.com/package/@protobufjs/base64/v/1.1.2)|1.1.2|BSD-3-Clause|页面|
|[@protobufjs/codegen](https://www.npmjs.com/package/@protobufjs/codegen/v/2.0.5)|2.0.5|BSD-3-Clause|页面|
|[@protobufjs/eventemitter](https://www.npmjs.com/package/@protobufjs/eventemitter/v/1.1.1)|1.1.1|BSD-3-Clause|页面|
|[@protobufjs/fetch](https://www.npmjs.com/package/@protobufjs/fetch/v/1.1.1)|1.1.1|BSD-3-Clause|页面|
|[@protobufjs/float](https://www.npmjs.com/package/@protobufjs/float/v/1.0.2)|1.0.2|BSD-3-Clause|页面|
|[@protobufjs/path](https://www.npmjs.com/package/@protobufjs/path/v/1.1.2)|1.1.2|BSD-3-Clause|页面|
|[@protobufjs/pool](https://www.npmjs.com/package/@protobufjs/pool/v/1.1.0)|1.1.0|BSD-3-Clause|页面|
|[@protobufjs/utf8](https://www.npmjs.com/package/@protobufjs/utf8/v/1.1.2)|1.1.2|BSD-3-Clause|页面|
|[@rollup/rollup-android-arm-eabi](https://www.npmjs.com/package/@rollup/rollup-android-arm-eabi/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-android-arm64](https://www.npmjs.com/package/@rollup/rollup-android-arm64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-android-x64](https://www.npmjs.com/package/@rollup/rollup-android-x64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-darwin-arm64](https://www.npmjs.com/package/@rollup/rollup-darwin-arm64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-darwin-x64](https://www.npmjs.com/package/@rollup/rollup-darwin-x64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-freebsd-arm64](https://www.npmjs.com/package/@rollup/rollup-freebsd-arm64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-freebsd-x64](https://www.npmjs.com/package/@rollup/rollup-freebsd-x64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-arm-gnueabihf](https://www.npmjs.com/package/@rollup/rollup-linux-arm-gnueabihf/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-arm-musleabihf](https://www.npmjs.com/package/@rollup/rollup-linux-arm-musleabihf/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-arm64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-arm64-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-arm64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-arm64-musl/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-loong64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-loong64-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-loong64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-loong64-musl/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-ppc64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-ppc64-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-ppc64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-ppc64-musl/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-riscv64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-riscv64-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-riscv64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-riscv64-musl/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-s390x-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-s390x-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-x64-gnu](https://www.npmjs.com/package/@rollup/rollup-linux-x64-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-linux-x64-musl](https://www.npmjs.com/package/@rollup/rollup-linux-x64-musl/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-openbsd-x64](https://www.npmjs.com/package/@rollup/rollup-openbsd-x64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-openharmony-arm64](https://www.npmjs.com/package/@rollup/rollup-openharmony-arm64/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-win32-arm64-msvc](https://www.npmjs.com/package/@rollup/rollup-win32-arm64-msvc/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-win32-ia32-msvc](https://www.npmjs.com/package/@rollup/rollup-win32-ia32-msvc/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-win32-x64-gnu](https://www.npmjs.com/package/@rollup/rollup-win32-x64-gnu/v/4.68.8)|4.68.8|MIT|页面|
|[@rollup/rollup-win32-x64-msvc](https://www.npmjs.com/package/@rollup/rollup-win32-x64-msvc/v/4.68.8)|4.68.8|MIT|页面|
|[@tailwindcss/node](https://www.npmjs.com/package/@tailwindcss/node/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide](https://www.npmjs.com/package/@tailwindcss/oxide/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-android-arm64](https://www.npmjs.com/package/@tailwindcss/oxide-android-arm64/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-darwin-arm64](https://www.npmjs.com/package/@tailwindcss/oxide-darwin-arm64/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-darwin-x64](https://www.npmjs.com/package/@tailwindcss/oxide-darwin-x64/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-freebsd-x64](https://www.npmjs.com/package/@tailwindcss/oxide-freebsd-x64/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-linux-arm-gnueabihf](https://www.npmjs.com/package/@tailwindcss/oxide-linux-arm-gnueabihf/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-linux-arm64-gnu](https://www.npmjs.com/package/@tailwindcss/oxide-linux-arm64-gnu/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-linux-arm64-musl](https://www.npmjs.com/package/@tailwindcss/oxide-linux-arm64-musl/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-linux-x64-gnu](https://www.npmjs.com/package/@tailwindcss/oxide-linux-x64-gnu/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-linux-x64-musl](https://www.npmjs.com/package/@tailwindcss/oxide-linux-x64-musl/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-wasm32-wasi](https://www.npmjs.com/package/@tailwindcss/oxide-wasm32-wasi/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-win32-arm64-msvc](https://www.npmjs.com/package/@tailwindcss/oxide-win32-arm64-msvc/v/4.3.5)|4.3.5|MIT|页面|
|[@tailwindcss/oxide-win32-x64-msvc](https://www.npmjs.com/package/@tailwindcss/oxide-win32-x64-msvc/v/4.3.5)|4.3.5|MIT|页面|
|[@tweenjs/tween.js](https://www.npmjs.com/package/@tweenjs/tween.js/v/23.1.3)|23.1.3|MIT|页面|
|[@tybys/wasm-util](https://www.npmjs.com/package/@tybys/wasm-util/v/0.10.3)|0.10.3|MIT|页面|
|[@types/estree](https://www.npmjs.com/package/@types/estree/v/1.0.10)|1.0.10|MIT|页面|
|[@types/node](https://www.npmjs.com/package/@types/node/v/26.6.12)|26.6.12|MIT|页面|
|[@types/stats.js](https://www.npmjs.com/package/@types/stats.js/v/0.17.4)|0.17.4|MIT|页面|
|[@types/webxr](https://www.npmjs.com/package/@types/webxr/v/0.5.24)|0.5.24|MIT|页面|
|[@volar/language-core](https://www.npmjs.com/package/@volar/language-core/v/2.4.15)|2.4.15|MIT|页面|
|[@volar/source-map](https://www.npmjs.com/package/@volar/source-map/v/2.4.15)|2.4.15|MIT|页面|
|[@volar/typescript](https://www.npmjs.com/package/@volar/typescript/v/2.4.15)|2.4.15|MIT|页面|
|[@vue/compiler-core](https://www.npmjs.com/package/@vue/compiler-core/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/compiler-dom](https://www.npmjs.com/package/@vue/compiler-dom/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/compiler-sfc](https://www.npmjs.com/package/@vue/compiler-sfc/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/compiler-ssr](https://www.npmjs.com/package/@vue/compiler-ssr/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/compiler-vue2](https://www.npmjs.com/package/@vue/compiler-vue2/v/2.7.16)|2.7.16|MIT|页面|
|[@vue/language-core](https://www.npmjs.com/package/@vue/language-core/v/2.2.12)|2.2.12|MIT|页面|
|[@vue/reactivity](https://www.npmjs.com/package/@vue/reactivity/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/runtime-core](https://www.npmjs.com/package/@vue/runtime-core/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/runtime-dom](https://www.npmjs.com/package/@vue/runtime-dom/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/server-renderer](https://www.npmjs.com/package/@vue/server-renderer/v/3.5.46)|3.5.46|MIT|页面|
|[@vue/shared](https://www.npmjs.com/package/@vue/shared/v/3.5.46)|3.5.46|MIT|页面|
|[agentdescent](https://pypi.org/project/agentdescent/0.4.6/)|0.4.6|MIT License|工作流服务|
|[aiofile](https://pypi.org/project/aiofile/3.12.3/)|3.12.3|Apache-2.0|工作流服务|
|[aiofiles](https://pypi.org/project/aiofiles/25.1.0/)|25.1.0|Apache Software License|工作流服务|
|[aiohappyeyeballs](https://pypi.org/project/aiohappyeyeballs/2.7.1/)|2.7.1|Python Software Foundation License|工作流服务|
|[aiohttp](https://pypi.org/project/aiohttp/3.14.5/)|3.14.5|Apache-2.0 AND MIT|工作流服务|
|[aioice](https://pypi.org/project/aioice/0.15.1/)|0.15.1|BSD-3-Clause|后端|
|[aiosignal](https://pypi.org/project/aiosignal/1.4.0/)|1.4.0|Apache Software License|工作流服务|
|[alembic](https://pypi.org/project/alembic/1.20.1/)|1.20.1|MIT|工作流服务|
|[alien-signals](https://www.npmjs.com/package/alien-signals/v/1.0.13)|1.0.13|MIT|页面|
|[annotated-doc](https://pypi.org/project/annotated-doc/0.0.5/)|0.0.5|MIT|工作流服务|
|[annotated-doc](https://pypi.org/project/annotated-doc/0.0.7/)|0.0.7|MIT|后端|
|[annotated-types](https://pypi.org/project/annotated-types/0.8.0/)|0.8.0|MIT|后端、工作流服务|
|[anthropic](https://pypi.org/project/anthropic/2.3.0/)|2.3.0|Apache Software License|工作流服务|
|[anyio](https://pypi.org/project/anyio/4.15.1/)|4.15.1|MIT|工作流服务|
|[anyio](https://pypi.org/project/anyio/4.16.0/)|4.16.0|MIT|后端|
|[attrs](https://pypi.org/project/attrs/26.1.0/)|26.1.0|MIT|工作流服务|
|[authlib](https://pypi.org/project/authlib/1.9.1/)|1.9.1|BSD License|工作流服务|
|[babel](https://pypi.org/project/babel/2.18.0/)|2.18.0|BSD License|工作流服务|
|[balanced-match](https://www.npmjs.com/package/balanced-match/v/1.0.2)|1.0.2|MIT|页面|
|[beartype](https://pypi.org/project/beartype/0.23.1/)|0.23.1|MIT|工作流服务|
|[beautifulsoup4](https://pypi.org/project/beautifulsoup4/4.15.0/)|4.15.0|MIT License|工作流服务|
|[brace-expansion](https://www.npmjs.com/package/brace-expansion/v/2.1.8)|2.1.8|MIT|页面|
|[cacheout](https://pypi.org/project/cacheout/0.17.0/)|0.17.0|MIT|工作流服务|
|[cachetools](https://pypi.org/project/cachetools/7.2.8/)|7.2.8|MIT|工作流服务|
|[caio](https://pypi.org/project/caio/0.12.10/)|0.12.10|Apache-2.0|工作流服务|
|[certifi](https://pypi.org/project/certifi/2026.10.23/)|2026.10.23|Mozilla Public License 2.0 (MPL 2.0)|工作流服务|
|[certifi](https://pypi.org/project/certifi/2026.11.20/)|2026.11.20|Mozilla Public License 2.0 (MPL 2.0)|后端|
|[cffi](https://pypi.org/project/cffi/2.1.1/)|2.1.1|MIT-0|后端、工作流服务|
|[charset-normalizer](https://pypi.org/project/charset-normalizer/3.5.2/)|3.5.2|MIT|工作流服务|
|[click](https://pypi.org/project/click/8.5.0/)|8.5.0|BSD-3-Clause|工作流服务|
|[click](https://pypi.org/project/click/8.5.1/)|8.5.1|BSD-3-Clause|后端|
|[cloudpickle](https://pypi.org/project/cloudpickle/3.1.3/)|3.1.3|BSD-3-Clause|后端|
|[colorama](https://pypi.org/project/colorama/0.4.6/)|0.4.6|BSD License|后端、工作流服务、执行引擎|
|[contourpy](https://pypi.org/project/contourpy/1.4.0/)|1.4.0|BSD-3-Clause|工作流服务|
|[courlan](https://pypi.org/project/courlan/1.4.0/)|1.4.0|Apache-2.0|工作流服务|
|[cryptography](https://pypi.org/project/cryptography/50.0.2/)|50.0.2|Apache-2.0 OR BSD-3-Clause|工作流服务|
|[cryptography](https://pypi.org/project/cryptography/51.0.1/)|51.0.1|Apache-2.0 OR BSD-3-Clause|后端|
|[csstype](https://www.npmjs.com/package/csstype/v/3.2.4)|3.2.4|MIT|页面|
|[cycler](https://pypi.org/project/cycler/0.12.1/)|0.12.1|BSD License|工作流服务|
|[cyclopts](https://pypi.org/project/cyclopts/5.3.2/)|5.3.2|Apache-2.0|工作流服务|
|[dashscope](https://pypi.org/project/dashscope/2.0.3/)|2.0.3|Apache Software License|工作流服务|
|[dateparser](https://pypi.org/project/dateparser/1.4.3/)|1.4.3|BSD-3-Clause|工作流服务|
|[de-indent](https://www.npmjs.com/package/de-indent/v/1.0.2)|1.0.2|MIT|页面|
|[detect-libc](https://www.npmjs.com/package/detect-libc/v/2.1.2)|2.1.2|Apache-2.0|页面|
|[dnspython](https://pypi.org/project/dnspython/2.9.1/)|2.9.1|ISC|工作流服务|
|[dnspython](https://pypi.org/project/dnspython/2.9.2/)|2.9.2|ISC|后端|
|[docstring-parser](https://pypi.org/project/docstring-parser/0.18.0/)|0.18.0|MIT License|工作流服务|
|[docx2txt](https://pypi.org/project/docx2txt/0.9/)|0.9|MIT|工作流服务|
|[email-validator](https://pypi.org/project/email-validator/2.3.0/)|2.3.0|The Unlicense (Unlicense)|工作流服务|
|[enhanced-resolve](https://www.npmjs.com/package/enhanced-resolve/v/5.27.0)|5.27.0|MIT|页面|
|[entities](https://www.npmjs.com/package/entities/v/7.0.1)|7.0.1|BSD-2-Clause|页面|
|[esbuild](https://www.npmjs.com/package/esbuild/v/0.25.12)|0.25.12|MIT|页面|
|[estree-walker](https://www.npmjs.com/package/estree-walker/v/2.0.2)|2.0.2|MIT|页面|
|[et-xmlfile](https://pypi.org/project/et-xmlfile/2.0.0/)|2.0.0|MIT License|工作流服务|
|[exceptiongroup](https://pypi.org/project/exceptiongroup/1.3.1/)|1.3.1|MIT License|工作流服务|
|[fastmcp](https://pypi.org/project/fastmcp/3.4.11/)|3.4.11|Apache-2.0|工作流服务|
|[fastmcp-slim](https://pypi.org/project/fastmcp-slim/3.4.11/)|3.4.11|Apache-2.0|工作流服务|
|[fdir](https://www.npmjs.com/package/fdir/v/6.5.0)|6.5.0|MIT|页面|
|[fflate](https://www.npmjs.com/package/fflate/v/0.8.4)|0.8.4|MIT|页面|
|[filelock](https://pypi.org/project/filelock/4.2.6/)|4.2.6|MIT|工作流服务|
|[flatbuffers](https://www.npmjs.com/package/flatbuffers/v/25.9.23)|25.9.23|Apache-2.0|页面|
|[fonttools](https://pypi.org/project/fonttools/4.68.0/)|4.68.0|MIT|工作流服务|
|[frozenlist](https://pypi.org/project/frozenlist/1.8.0/)|1.8.0|Apache-2.0|工作流服务|
|[fsevents](https://www.npmjs.com/package/fsevents/v/2.3.3)|2.3.3|MIT|页面|
|[fsspec](https://pypi.org/project/fsspec/2026.9.0/)|2026.9.0|BSD-3-Clause|工作流服务|
|[gitcode-api](https://pypi.org/project/gitcode-api/1.3.4/)|1.3.4|MIT|工作流服务|
|[google-crc32c](https://pypi.org/project/google-crc32c/1.9.1/)|1.9.1|Apache-2.0|后端|
|[graceful-fs](https://www.npmjs.com/package/graceful-fs/v/4.2.12)|4.2.12|BlueOak-1.0.0|页面|
|[greenlet](https://pypi.org/project/greenlet/3.5.6/)|3.5.6|MIT AND PSF-2.0|后端、工作流服务|
|[griffelib](https://pypi.org/project/griffelib/2.4.1/)|2.4.1|ISC|工作流服务|
|[grpcio](https://pypi.org/project/grpcio/1.85.1/)|1.85.1|Apache-2.0|工作流服务|
|[guid-typescript](https://www.npmjs.com/package/guid-typescript/v/1.0.9)|1.0.9|ISC|页面|
|[h11](https://pypi.org/project/h11/0.16.0/)|0.16.0|MIT License|后端、工作流服务|
|[he](https://www.npmjs.com/package/he/v/1.2.0)|1.2.0|MIT|页面|
|[hf-xet](https://pypi.org/project/hf-xet/1.8.0/)|1.8.0|Apache-2.0|工作流服务|
|[htmldate](https://pypi.org/project/htmldate/1.11.0/)|1.11.0|Apache-2.0|工作流服务|
|[httpcore](https://pypi.org/project/httpcore/1.0.9/)|1.0.9|BSD-3-Clause|后端、工作流服务|
|[httpcore2](https://pypi.org/project/httpcore2/2.16.0/)|2.16.0|BSD-3-Clause|工作流服务|
|[httptools](https://pypi.org/project/httptools/0.9.0/)|0.9.0|MIT|后端|
|[httpx](https://pypi.org/project/httpx/0.28.1/)|0.28.1|BSD License|工作流服务|
|[httpx-sse](https://pypi.org/project/httpx-sse/0.4.3/)|0.4.3|MIT|工作流服务|
|[httpx2](https://pypi.org/project/httpx2/2.16.0/)|2.16.0|BSD-3-Clause|工作流服务|
|[httpx2-jsfetch](https://pypi.org/project/httpx2-jsfetch/1.0/)|1.0|BSD-3-Clause|工作流服务|
|[huggingface-hub](https://pypi.org/project/huggingface-hub/2.4.0/)|2.4.0|Apache Software License|工作流服务|
|[idna](https://pypi.org/project/idna/3.20/)|3.20|BSD-3-Clause|后端、工作流服务|
|[ifaddr](https://pypi.org/project/ifaddr/0.2.0/)|0.2.0|MIT License|后端|
|[iniconfig](https://pypi.org/project/iniconfig/2.3.1/)|2.3.1|MIT|后端、工作流服务、执行引擎|
|[jaraco-classes](https://pypi.org/project/jaraco-classes/3.4.0/)|3.4.0|MIT License|工作流服务|
|[jaraco-context](https://pypi.org/project/jaraco-context/6.1.2/)|6.1.2|MIT|工作流服务|
|[jaraco-functools](https://pypi.org/project/jaraco-functools/4.6.0/)|4.6.0|MIT|工作流服务|
|[jeepney](https://pypi.org/project/jeepney/0.9.0/)|0.9.0|MIT|工作流服务|
|[jiter](https://pypi.org/project/jiter/0.18.0/)|0.18.0|MIT|工作流服务|
|[jiti](https://www.npmjs.com/package/jiti/v/2.7.0)|2.7.0|MIT|页面|
|[joblib](https://pypi.org/project/joblib/1.6.0/)|1.6.0|BSD-3-Clause|后端|
|[joserfc](https://pypi.org/project/joserfc/1.7.7/)|1.7.7|BSD License|工作流服务|
|[json-repair](https://pypi.org/project/json-repair/0.64.2/)|0.64.2|MIT|工作流服务|
|[jsonref](https://pypi.org/project/jsonref/1.1.0/)|1.1.0|MIT|工作流服务|
|[jsonschema](https://pypi.org/project/jsonschema/4.26.0/)|4.26.0|MIT|工作流服务|
|[jsonschema-path](https://pypi.org/project/jsonschema-path/0.5.0/)|0.5.0|Apache Software License|工作流服务|
|[jsonschema-specifications](https://pypi.org/project/jsonschema-specifications/2025.9.1/)|2025.9.1|MIT|工作流服务|
|[justext](https://pypi.org/project/justext/3.0.2/)|3.0.2|BSD License|工作流服务|
|[keyring](https://pypi.org/project/keyring/25.7.0/)|25.7.0|MIT|工作流服务|
|[kiwisolver](https://pypi.org/project/kiwisolver/1.5.1/)|1.5.1|BSD License|工作流服务|
|[lightningcss](https://www.npmjs.com/package/lightningcss/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-android-arm64](https://www.npmjs.com/package/lightningcss-android-arm64/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-darwin-arm64](https://www.npmjs.com/package/lightningcss-darwin-arm64/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-darwin-x64](https://www.npmjs.com/package/lightningcss-darwin-x64/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-freebsd-x64](https://www.npmjs.com/package/lightningcss-freebsd-x64/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-linux-arm-gnueabihf](https://www.npmjs.com/package/lightningcss-linux-arm-gnueabihf/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-linux-arm64-gnu](https://www.npmjs.com/package/lightningcss-linux-arm64-gnu/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-linux-arm64-musl](https://www.npmjs.com/package/lightningcss-linux-arm64-musl/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-linux-x64-gnu](https://www.npmjs.com/package/lightningcss-linux-x64-gnu/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-linux-x64-musl](https://www.npmjs.com/package/lightningcss-linux-x64-musl/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-win32-arm64-msvc](https://www.npmjs.com/package/lightningcss-win32-arm64-msvc/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[lightningcss-win32-x64-msvc](https://www.npmjs.com/package/lightningcss-win32-x64-msvc/v/1.33.0)|1.33.0|MPL-2.0|页面|
|[loguru](https://pypi.org/project/loguru/0.7.3/)|0.7.3|MIT License|工作流服务|
|[long](https://www.npmjs.com/package/long/v/5.3.2)|5.3.2|Apache-2.0|页面|
|[lxml](https://pypi.org/project/lxml/6.1.3/)|6.1.3|BSD-3-Clause|后端、工作流服务|
|[lxml-html-clean](https://pypi.org/project/lxml-html-clean/0.4.6/)|0.4.6|BSD-3-Clause|工作流服务|
|[magic-string](https://www.npmjs.com/package/magic-string/v/0.30.21)|0.30.21|MIT|页面|
|[magic-string](https://www.npmjs.com/package/magic-string/v/1.4.5)|1.4.5|MIT|页面|
|[mako](https://pypi.org/project/mako/1.4.3/)|1.4.3|MIT|工作流服务|
|[markdown-it-py](https://pypi.org/project/markdown-it-py/4.2.0/)|4.2.0|MIT License|工作流服务|
|[markupsafe](https://pypi.org/project/markupsafe/3.0.4/)|3.0.4|BSD-3-Clause|工作流服务|
|[matplotlib](https://pypi.org/project/matplotlib/3.11.2/)|3.11.2|Python Software Foundation License|工作流服务|
|[mcp](https://pypi.org/project/mcp/1.30.0/)|1.30.0|MIT License|工作流服务|
|[mdurl](https://pypi.org/project/mdurl/0.1.2/)|0.1.2|MIT License|工作流服务|
|[mermaid-py](https://pypi.org/project/mermaid-py/0.8.4/)|0.8.4|MIT|工作流服务|
|[meshoptimizer](https://www.npmjs.com/package/meshoptimizer/v/1.1.1)|1.1.1|MIT|页面|
|[minimatch](https://www.npmjs.com/package/minimatch/v/9.0.9)|9.0.9|ISC|页面|
|[more-itertools](https://pypi.org/project/more-itertools/11.2.1/)|11.2.1|MIT|工作流服务|
|[muggle-string](https://www.npmjs.com/package/muggle-string/v/0.4.1)|0.4.1|MIT|页面|
|[multidict](https://pypi.org/project/multidict/7.2.1/)|7.2.1|Apache-2.0|工作流服务|
|[nanoid](https://www.npmjs.com/package/nanoid/v/3.3.20)|3.3.20|MIT|页面|
|[narwhals](https://pypi.org/project/narwhals/2.29.0/)|2.29.0|MIT|后端|
|[numpy](https://pypi.org/project/numpy/2.5.4/)|2.5.4|BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0|工作流服务|
|[oauthlib](https://pypi.org/project/oauthlib/4.0.1/)|4.0.1|BSD-3-Clause|工作流服务|
|[onnxruntime-common](https://www.npmjs.com/package/onnxruntime-common/v/1.31.1)|1.31.1|MIT|页面|
|[openai](https://pypi.org/project/openai/3.42.0/)|3.42.0|Apache-2.0|工作流服务|
|[openapi-pydantic](https://pypi.org/project/openapi-pydantic/0.6.0/)|0.6.0|MIT License|工作流服务|
|[openpyxl](https://pypi.org/project/openpyxl/3.1.5/)|3.1.5|MIT License|工作流服务|
|[opentelemetry-api](https://pypi.org/project/opentelemetry-api/1.45.2/)|1.45.2|Apache-2.0|后端、工作流服务|
|[opentelemetry-sdk](https://pypi.org/project/opentelemetry-sdk/1.45.2/)|1.45.2|Apache-2.0|工作流服务|
|[opentelemetry-semantic-conventions](https://pypi.org/project/opentelemetry-semantic-conventions/0.66b2/)|0.66b2|Apache-2.0|工作流服务|
|[orjson](https://pypi.org/project/orjson/3.13.0/)|3.13.0|MPL-2.0 AND (Apache-2.0 OR MIT)|工作流服务|
|[packaging](https://pypi.org/project/packaging/26.3/)|26.3|Apache-2.0 OR BSD-2-Clause|工作流服务|
|[packaging](https://pypi.org/project/packaging/26.4/)|26.4|Apache-2.0 OR BSD-2-Clause|后端、执行引擎|
|[pandas](https://pypi.org/project/pandas/3.1.0/)|3.1.0|BSD-3-Clause|工作流服务|
|[path-browserify](https://www.npmjs.com/package/path-browserify/v/1.0.1)|1.0.1|MIT|页面|
|[pathable](https://pypi.org/project/pathable/0.6.0/)|0.6.0|Apache Software License|工作流服务|
|[pdfminer-six](https://pypi.org/project/pdfminer-six/20260107/)|20260107|MIT|工作流服务|
|[pdfplumber](https://pypi.org/project/pdfplumber/0.11.10/)|0.11.10|MIT License|工作流服务|
|[picocolors](https://www.npmjs.com/package/picocolors/v/1.1.1)|1.1.1|ISC|页面|
|[picomatch](https://www.npmjs.com/package/picomatch/v/4.0.7)|4.0.7|MIT|页面|
|[pillow](https://pypi.org/project/pillow/13.0.0/)|13.0.0|MIT-CMU|工作流服务|
|[platform](https://www.npmjs.com/package/platform/v/1.3.6)|1.3.6|MIT|页面|
|[platformdirs](https://pypi.org/project/platformdirs/4.14.2/)|4.14.2|MIT|工作流服务|
|[playwright-core](https://www.npmjs.com/package/playwright-core/v/1.66.0)|1.66.0|Apache-2.0|页面|
|[pluggy](https://pypi.org/project/pluggy/1.7.0/)|1.7.0|MIT License|后端、工作流服务、执行引擎|
|[portalocker](https://pypi.org/project/portalocker/4.4.2/)|4.4.2|BSD-3-Clause|工作流服务|
|[postcss](https://www.npmjs.com/package/postcss/v/8.5.33)|8.5.33|MIT|页面|
|[propcache](https://pypi.org/project/propcache/0.5.4/)|0.5.4|Apache-2.0|工作流服务|
|[protobuf](https://pypi.org/project/protobuf/7.36.2/)|7.36.2|3-Clause BSD License|工作流服务|
|[protobufjs](https://www.npmjs.com/package/protobufjs/v/7.6.6)|7.6.6|BSD-3-Clause|页面|
|[py-key-value-aio](https://pypi.org/project/py-key-value-aio/0.4.6/)|0.4.6|Apache-2.0|工作流服务|
|[pycparser](https://pypi.org/project/pycparser/3.12/)|3.12|BSD-3-Clause|后端、工作流服务|
|[pycryptodome](https://pypi.org/project/pycryptodome/4.2.0/)|4.2.0|BSD-2-Clause AND Unlicense AND MIT|工作流服务|
|[pydantic](https://pypi.org/project/pydantic/2.14.2/)|2.14.2|MIT|工作流服务|
|[pydantic-core](https://pypi.org/project/pydantic-core/2.50.2/)|2.50.2|MIT|工作流服务|
|[pydantic-core](https://pypi.org/project/pydantic-core/2.50.5/)|2.50.5|MIT|后端|
|[pydantic-settings](https://pypi.org/project/pydantic-settings/2.16.2/)|2.16.2|MIT|工作流服务|
|[pyee](https://pypi.org/project/pyee/13.0.1/)|13.0.1|MIT License|后端|
|[pyee](https://pypi.org/project/pyee/16.1.0/)|16.1.0|MIT License|后端|
|[pygments](https://pypi.org/project/pygments/2.21.0/)|2.21.0|BSD-2-Clause|后端、工作流服务、执行引擎|
|[pyjwt](https://pypi.org/project/pyjwt/2.15.1/)|2.15.1|MIT|工作流服务|
|[pylibsrtp](https://pypi.org/project/pylibsrtp/1.1.0/)|1.1.0|BSD-3-Clause|后端|
|[pymilvus](https://pypi.org/project/pymilvus/2.6.9/)|2.6.9|Apache Software License|工作流服务|
|[pyopenssl](https://pypi.org/project/pyopenssl/26.5.1/)|26.5.1|Apache-2.0|后端|
|[pyoxigraph](https://pypi.org/project/pyoxigraph/0.5.13/)|0.5.13|Apache Software License / MIT License|工作流服务|
|[pyparsing](https://pypi.org/project/pyparsing/3.3.3/)|3.3.3|MIT|工作流服务|
|[pypdfium2](https://pypi.org/project/pypdfium2/5.14.0/)|5.14.0|BSD-3-Clause, Apache-2.0, dependency licenses|工作流服务|
|[pyperclip](https://pypi.org/project/pyperclip/1.11.0/)|1.11.0|BSD License|工作流服务|
|[pysbd](https://pypi.org/project/pysbd/0.3.4/)|0.3.4|MIT License|工作流服务|
|[python-dateutil](https://pypi.org/project/python-dateutil/3.0.0/)|3.0.0|BSD License / Apache Software License|工作流服务|
|[python-docx](https://pypi.org/project/python-docx/1.2.0/)|1.2.0|MIT License|工作流服务|
|[python-multipart](https://pypi.org/project/python-multipart/0.0.33/)|0.0.33|Apache-2.0|工作流服务|
|[pytz](https://pypi.org/project/pytz/2026.6/)|2026.6|MIT License|工作流服务|
|[pywin32](https://pypi.org/project/pywin32/312/)|312|Python Software Foundation License|工作流服务|
|[pywin32-ctypes](https://pypi.org/project/pywin32-ctypes/0.2.3/)|0.2.3|BSD-3-Clause|工作流服务|
|[pyyaml](https://pypi.org/project/pyyaml/6.0.3/)|6.0.3|MIT License|工作流服务|
|[pyyaml](https://pypi.org/project/pyyaml/6.0.4/)|6.0.4|MIT License|后端|
|[referencing](https://pypi.org/project/referencing/0.37.0/)|0.37.0|MIT|工作流服务|
|[regex](https://pypi.org/project/regex/2026.9.29/)|2026.9.29|Apache-2.0 AND CNRI-Python|工作流服务|
|[requests](https://pypi.org/project/requests/2.34.2/)|2.34.2|Apache Software License|工作流服务|
|[rich](https://pypi.org/project/rich/15.0.0/)|15.0.0|MIT License|工作流服务|
|[rich-rst](https://pypi.org/project/rich-rst/2.2.0/)|2.2.0|MIT|工作流服务|
|[rollup](https://www.npmjs.com/package/rollup/v/4.68.8)|4.68.8|MIT|页面|
|[rpds-py](https://pypi.org/project/rpds-py/2026.9.1/)|2026.9.1|MIT|工作流服务|
|[safetensors](https://pypi.org/project/safetensors/0.8.0/)|0.8.0|Apache Software License|工作流服务|
|[scipy](https://pypi.org/project/scipy/1.17.1/)|1.17.1|BSD License|后端|
|[scipy](https://pypi.org/project/scipy/1.18.1/)|1.18.1|BSD License|后端|
|[secretstorage](https://pypi.org/project/secretstorage/3.5.0/)|3.5.0|BSD-3-Clause|工作流服务|
|[setuptools](https://pypi.org/project/setuptools/84.2.1/)|84.2.1|MIT|工作流服务|
|[shellingham](https://pypi.org/project/shellingham/1.5.4/)|1.5.4|ISC License (ISCL)|工作流服务|
|[sherpa-onnx-core](https://pypi.org/project/sherpa-onnx-core/2.0.4/)|2.0.4|Apache-2.0|后端|
|[six](https://pypi.org/project/six/1.17.0/)|1.17.0|MIT License|工作流服务|
|[sniffio](https://pypi.org/project/sniffio/1.3.1/)|1.3.1|MIT License / Apache Software License|工作流服务|
|[soupsieve](https://pypi.org/project/soupsieve/2.10/)|2.10|MIT|后端|
|[soupsieve](https://pypi.org/project/soupsieve/3.0.4/)|3.0.4|MIT|工作流服务|
|[soupsieve](https://pypi.org/project/soupsieve/4.1.5/)|4.1.5|MIT|后端|
|[source-map-js](https://www.npmjs.com/package/source-map-js/v/1.2.4)|1.2.4|BSD-3-Clause|页面|
|[sqlalchemy](https://pypi.org/project/sqlalchemy/2.1.6/)|2.1.6|MIT|工作流服务|
|[sqlmodel](https://pypi.org/project/sqlmodel/0.0.48/)|0.0.48|MIT|工作流服务|
|[sse-starlette](https://pypi.org/project/sse-starlette/3.6.0/)|3.6.0|BSD-3-Clause|工作流服务|
|[starlette](https://pypi.org/project/starlette/1.10.0/)|1.10.0|BSD-3-Clause|后端、工作流服务|
|[tapable](https://www.npmjs.com/package/tapable/v/2.3.4)|2.3.4|MIT|页面|
|[tenacity](https://pypi.org/project/tenacity/9.2.1/)|9.2.1|Apache-2.0|工作流服务|
|[threadpoolctl](https://pypi.org/project/threadpoolctl/3.8.0/)|3.8.0|BSD-3-Clause|后端|
|[tiktoken](https://pypi.org/project/tiktoken/0.14.0/)|0.14.0|MIT|工作流服务|
|[tinyglobby](https://www.npmjs.com/package/tinyglobby/v/0.2.17)|0.2.17|MIT|页面|
|[tld](https://pypi.org/project/tld/0.13.2/)|0.13.2|MPL-1.1 OR GPL-2.0-only OR LGPL-2.1-or-later|工作流服务|
|[tokenizers](https://pypi.org/project/tokenizers/0.23.3/)|0.23.3|Apache Software License|工作流服务|
|[tqdm](https://pypi.org/project/tqdm/4.70.1/)|4.70.1|MPL-2.0 AND MIT|工作流服务|
|[trafilatura](https://pypi.org/project/trafilatura/2.3.1/)|2.3.1|Apache-2.0|工作流服务|
|[transformers](https://pypi.org/project/transformers/5.22.1/)|5.22.1|Apache 2.0 License|工作流服务|
|[truststore](https://pypi.org/project/truststore/0.10.5/)|0.10.5|MIT|工作流服务|
|[tslib](https://www.npmjs.com/package/tslib/v/2.8.1)|2.8.1|0BSD|页面|
|[typer](https://pypi.org/project/typer/0.27.3/)|0.27.3|MIT|工作流服务|
|[typing-extensions](https://pypi.org/project/typing-extensions/4.16.0/)|4.16.0|PSF-2.0|后端、工作流服务|
|[typing-inspection](https://pypi.org/project/typing-inspection/0.4.4/)|0.4.4|MIT|工作流服务|
|[typing-inspection](https://pypi.org/project/typing-inspection/0.4.5/)|0.4.5|MIT|后端|
|[tzdata](https://pypi.org/project/tzdata/2026.6/)|2026.6|Apache-2.0|工作流服务|
|[tzlocal](https://pypi.org/project/tzlocal/5.4.5/)|5.4.5|MIT|工作流服务|
|[uncalled-for](https://pypi.org/project/uncalled-for/0.4.1/)|0.4.1|MIT|工作流服务|
|[undici-types](https://www.npmjs.com/package/undici-types/v/8.9.0)|8.9.0|MIT|页面|
|[urllib3](https://pypi.org/project/urllib3/2.8.0/)|2.8.0|MIT|工作流服务|
|[uuid](https://www.npmjs.com/package/uuid/v/9.0.0)|9.0.0|MIT|页面|
|[uvloop](https://pypi.org/project/uvloop/0.23.0/)|0.23.0|Apache-2.0 / MIT|后端|
|[vscode-uri](https://www.npmjs.com/package/vscode-uri/v/3.2.0)|3.2.0|MIT|页面|
|[watchfiles](https://pypi.org/project/watchfiles/1.3.0/)|1.3.0|MIT License|后端、工作流服务|
|[websocket-client](https://pypi.org/project/websocket-client/1.9.2/)|1.9.2|Apache-2.0|工作流服务|
|[websockets](https://pypi.org/project/websockets/17.4/)|17.4|BSD-3-Clause|工作流服务|
|[win32-setctime](https://pypi.org/project/win32-setctime/1.2.1/)|1.2.1|MIT License|工作流服务|
|[yarl](https://pypi.org/project/yarl/1.25.1/)|1.25.1|Apache-2.0|工作流服务|

</details>
