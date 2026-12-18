# 中文采访音频、实战分流和回场改判

本目录包含冻结题目、分轨语音回放、同模型推理和离线计分工具。产品入口在Studio语音面试中。浏览器使用本地Vosk生成字幕和插话信号。用户点击“发送上段录音到项目服务复听”后，浏览器才上传所选片段，服务返回SenseVoice文稿，点击“采用这段文稿”写回草稿。工作流的判断模型为百炼`qwen3.8-flash`。

## 部署复听

1. 在`backend`执行`uv sync --extra voice-review --frozen`。
2. 将固定模型的`model.int8.onnx`、`tokens.txt`存放在同一目录，在启动后端的环境中设置`INTERVIEW_SENSEVOICE_DIR`指向该目录。ONNX的SHA-256为`c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51`。[模型文件](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/2365baeacb507f821a0c8120fcee3d484dba7a07)
3. 浏览器端运行`python frontend/scripts/prepare_voice.py`准备Vosk模型，再按仓库说明启动前后端和openJiuwen。百炼兼容接口、服务令牌及模型沿用现有部署。默认口述只生成本地听写。复听接口需要登录，单次接收最长20秒的16kHz单声道PCM，内存解码。

## 实验复现

- 从MagicData固定revision获取`TXT/*.txt`置入新的证据目录；录音仅用于内部学术研究。运行`corpus.py ROOT freeze`后用`corpus.py ROOT fetch`按时间获取双人对应波形，`cases.py ROOT`生成首批代码项目与独立标签。`reserve.py ROOT ROOT/reserve`冻结下一批，再对该目录执行`corpus.py ROOT/reserve fetch`。题目与动作、回场标签分文件存放。[语料卡](https://huggingface.co/datasets/MagicDataTech/multi-stream-spontaneous-conversation-training-datasets_chinese/blob/156a68949f65c084ea04710825d21dbdb4ae6519/README.md)
- 在安装Vosk的Python环境中运行`decode.py ROOT VOSK_MODEL_DIR`，再从仓库根目录执行`node --experimental-strip-types benchmarks/human_voice/voice-replay.mjs ROOT`。若需要两批数据，应对两个目录分别运行。Node 22.20支持直接加载产品的TypeScript话轮策略。
- `second_pass.py ROOT SENSEVOICE_DIR`解码整条录音，用于识别上限对照。`service_relisten.py ROOT STUDIO_URL`用本场时间戳取最后可编辑片段，调用实际复听接口。`relisten-packets.mjs ROOT`复用前端草稿修订函数，生成采用复听文稿后的输入。该策略按用户全部采用模拟，浏览器另有独立交互验证。
- `compare.py INPUTS OUTPUT --arms workflow factored direct short --engine-repo REPO --endpoint SDK_URL`在SDK虚拟环境运行。固定版与新版应使用各自的工作树、常驻服务和独立输出文件。各工作流服务同时最多处理两次推理。首次回执保留，暂时性传输失败可通过`--retry-transient FIRST_OUTPUT`另存补跑结果。输入不含金标。
- `score.py ROOT`按来源与阶段读取实验文件，校验配对请求的内容哈希，重算`scores.json`与`decision-scores.jsonl`。本轮文件名映射与实际运行条件见B模块实测报告。`browser.cjs`走Chrome真实页面、虚拟麦克风、授权复听接口与显式采用。它接受`STUDIO_URL`、`VOICE_WAV`、`CAPTURE_OUT`、`CHROME_PATH`、`PLAYWRIGHT_MODULE`，可用`WAIT_FOR_HEARD`指定等待的听写片段，`EXPECT_WORDS`指定复听核验词。
## 成对回放实际重叠话轮

用 `node --experimental-strip-types benchmarks/human_voice/paired-floor.mjs AUDIO_DIR PRIOR_VOICE_FLOOR_TS OUT.jsonl` 对照当前实现和一个固定版本。两个版本接收同一条16kHz麦克风流、64毫秒一帧的声学特征和相同的增量听写。`AUDIO_DIR/clips.json`中的每项含`id`、`label`（`yield`或`hold`）、`on_ms`和`cutoff_ms`，后两项都以该剪辑起点为零。`decode.jsonl`沿用`decode.py`输出的`rms`、`crossings`和`events`。在原说话人结束或后续独立发言开始时截止。输出保留未让话和提前触发的样本。已触发样本的中位时延与及时率、附和误停率一起报告。

新版可复听当前草稿最近连续接受的多段口述，总计不超过20秒。用户点击发送并采用后才替换对应草稿；当时的草稿已被手改且无法安全定位时，会提示手动合并。面试阶段记录随登录用户自己的`/api/studio/report/{mission_id}`返回，字段为`interview_timelines`。每个回场追问可通过`receipt_id`找到实战观察，并通过`previous_turn_id`找到原答。

### 追踪一次停播决定

运行 `node --experimental-strip-types benchmarks/human_voice/staged-floor.mjs AUDIO_DIR PRIOR_VOICE_FLOOR_TS SILERO_JSON OUT.jsonl`。Silero文件按剪辑ID保存16kHz音频每512个采样点的语音概率。四个对照分别为固定旧版、仅依据听写决定的策略，以及在同一听写策略上增加384或640毫秒有声门槛的两种策略。每条回放记录保留首次可测信号、有声判定、首次文字、首次附和、触发原因和停播请求。所有时间从剪辑开始计，`delay_ms`相对于标注开口，可为负。空值表示截止前无相应事件。

产品中的`voice_playbacks`跟随已提交的面试轮次，每轮保留最近六次题干播报。时钟起点为浏览器语音合成的`onstart`，`end_ms`记录播放结束、异常或取消请求。测量扬声器实际停声需要单独回录。

### 可选的快速让话

运行`python frontend/scripts/prepare_intent.py`，或用`--model`指定已下载的[Pipecat FP32 ONNX权重](https://huggingface.co/pipecat-ai/backchannel-detector/tree/4896f4774cdf1a9c5b581b0cd4a0c4000e8bb854)。脚本核对SHA256后写入本机静态资源目录，生产构建需在准备完成后重新运行。使用前仍需安装原中文Vosk模型。实验选项默认关闭；没有模型时会明示，关闭该选项可继续原有语音面试。

浏览器在同一个16kHz采集链上分别启用“同步参考朗读”和“快速让话”。前者把题干发给Windows部署机生成WAV，后者仅在本机使用ONNX Runtime Web。64ms块在去回声后依序拆成40ms模型输入，保留余样。连续两块的接话概率达到0.85时可以先于听写取消播报，原声学与听写逻辑也能先触发。新播报重建模型缓存，已取消播报的迟到结果不得转移到下一问题。模型使用英语训练，中文短附和可能误停。复盘中`intent_frames`是已处理块数，`peak_intent_milli`是峰值乘1000后的整数，`intent`标记由该路径发出的取消请求。上述字段只用于交互诊断。

双轨回放可在命令末尾传入面试官声道的流式听写JSONL。每行含同一剪辑的`id`和`events`，每个事件为“回调毫秒、增量文本、是否终稿”三元组。回放只读取截至候选人听写回调时已返回的另一轨文字，并记录首次疑似串音的`first_playback_match`。浏览器端参考本地朗读已经过词边界的文字。比较停播策略时分别计算纯附和的误停、接话意图显现之前的抢停、截止前的漏接和及时接住时的时延。Windows输出回环与独立麦克风收音分别保存，房间麦克风未通过校准的录次保留失败原因。
