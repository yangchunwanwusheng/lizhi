# 模拟面试的临场练习

“视频＋语音”默认进入临场练习。点“开启声音与画面分析”后，浏览器会分别请求麦克风和摄像头权限。也可选“只分析声音”，或在“语音＋文字”下勾选声音分析。切到“数字人对话”才会出现虚拟面试官和独立的画面分享选项。

## 数据流与边界

- 音频使用现有的本地采集流。面试官朗读、生成语音和等待提交结果时暂停采样。累计时间以候选人的音频采集时钟为准，可能和面试墙钟不同。
- 摄像头画面经缩放后由浏览器的独立线程处理。同一时刻最多保留一帧待处理画面。临场分析没有WebRTC对端，不上传音视频、关键点、声纹向量或分析摘要。语音面试原有的“发送到项目服务复听”、数字人模式下的画面分享和用户主动录制，仍然各自需要显式操作。
- 只有服务端确认保存的回答才关联临场摘要。遇到丢响应时，先用本次提交标识、场次和预期版本复核，再使用真实回答ID。模型、技术评分、工作台和对外报告导出不读这些指标。
- 摘要按场次和回答写到当前标签页的sessionStorage。它只包含统计量、时间点和已唯一匹配的文字位置。关闭标签页、退出登录或点“清除本场摘要”可清除。存储受限时只保留当前页面内存中的数据。切题时重新建立本题参考值，暂停或离开时释放处理中的图像与设备。
- 检测不到脸、出现多张脸、肩膀或手指不在画面内时，相应指标留缺。镜头移动、光照、遮挡、设备降噪和识别错误会影响结果。不能据此判断情绪、诚信、性格或岗位胜任力。

## 练习中的支持

面试中可在“调整面试节奏”里主动暂停、打开分步提示或选用单点简问。暂停会冻结服务端面试计时并释放设备。20秒只是帮助本人整理思路的参考，到时不会自动恢复。开启单点简问后，普通口头题只把简问偏好传给面试官。源码题和实战回执仍采用各自的验证规则。

开启临场分析和轻提示后，本地会在较长停顿或个人语速、音量明显变化时提供一次可忽略的提示。静默本身不会提交作答。识别到单独一句“我有点紧张”时会显示本机选项，可以继续、加入草稿或选择暂停。说“我想暂停一下”是明确的暂停指令。

结束面试后，在临场复盘里选中具体时刻可以带着对应目标再练一次，最多90秒。用原题和相同时间刻度对照两次表达。重练在本机运行，离开当前页后清除，不覆盖正式记录。只记录能够在已提交回答中唯一匹配的听写位置，不将更正前内容冒充原答。

## 指标含义

| 观察项 | 计算与展示 |
| --- | --- |
| 音高 | 在65至480Hz的搜索范围内用归一化自相关估计基频，排除缺少稳定周期的片段。 |
| 音量 | 由麦克风去直流后的均方根得到dBFS。摘要只统计有声片段，不作声压级解释。 |
| 音色 | 70至4000Hz频段内，以幅度加权的频谱重心。用于对照同一收音条件下的明暗变化。 |
| 停顿与语速 | 两段有效发声之间至少1.2秒的间隔。估计语速按最终听写单位和首尾发声时间计算，汉字各计一单位，连续数字或英文单词各计一单位。 |
| 表情 | 相对于本题开头可用画面的嘴角、眉部系数变化及鼻尖相对眼角中点的水平偏移。 |
| 动作 | 肩线角度、按肩宽归一化的上身位置，以及手腕和至少两个手部参考点可见时的移动。只标记持续变化。 |

图中每秒聚合一次，长回答的显示点数会压缩到180个以内。每题最多分析20分钟。主要范围取第10到第90百分位，阈值只用于给练习者定位时刻，准备交付前仍需在自愿参加的真人环境下检查适配性。

## 本地部署

在frontend目录执行以下命令。系统需要Node、Python 3.11以上和启用了摄像头、音频采集与Worker的浏览器。设备访问请使用本机地址或HTTPS。

```powershell
npm ci
python scripts/prepare_voice.py
python scripts/prepare_observations.py
npm run build
node --experimental-strip-types --test tests/*.test.mjs
```

离线时可传入`python scripts/prepare_observations.py --source D:\models\mediapipe`。目录中应有`face_landmarker.task`和`pose_landmarker_lite.task`。脚本固定版本并校验SHA-256。运行时从本站加载WASM和模型。Docker构建可以把这两个文件放在voice-archive上下文中，或用`WITH_LOCAL_OBSERVATIONS=0`构建没有视觉模型的版本，界面会提示并关闭镜头，声音分析可继续。

浏览器使用[MediaPipe面部检测](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker?tab=Web)和[姿态检测](https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker?tab=Web)。SDK许可证与依赖说明见public/licenses。独立线程分别实例化两个任务，复用同一份本机WASM资源。

## 可选朗读

在项目根目录执行`uv sync --project backend --extra voice-review`。在服务工作目录下准备模型，建议用仓库外的独立目录。Windows的FST读取器对非ASCII路径有限制，优先从模型父目录启动服务，用相对目录名配置。

```powershell
python scripts/prepare_interview_voice.py --variant melo --output D:\models
python scripts/prepare_interview_voice.py --variant fp32 --output D:\models
$env:INTERVIEW_MELO_DIR = 'D:\models\vits-melo-tts-zh_en'
$env:INTERVIEW_KOKORO_DIR = 'D:\models\kokoro-multi-lang-v1_1'
```

可只装其中一种。清亮女声使用[MeloTTS](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html)，柔和女声和沉稳男声使用[Kokoro](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro.html)。慢速、正常、稍快通过独立的时间伸缩区分，音色与角色可以自由搭配。候场和面试使用同一句中文样音。界面选择保留在当前标签页，慢速重听只对这一次生效。过长的中文题目在转成适合朗读的文本后分段合成，确认语句的结束位置由实际音频长度确定。英文题优先使用本机英语音色。未安装自然音色时可使用Windows本机语音。模型和声音数据文件单独获取，不提交到Git。

## 浏览器回归

使用独立本机SQLite练习实例，禁用模型服务并加载上述前端静态文件。将STUDIO_URL指向该实例，PLAYWRIGHT_MODULE和CHROME_PATH指向本机Playwright与Chrome。然后运行以下脚本。

```powershell
node tests/browser/interviewModes.cjs
node tests/browser/interviewVoices.cjs
node tests/browser/interviewDelivery.cjs
```

脚本只用模拟设备与程序生成的测试信号，检查模式切换、授权失败、音高、停顿、媒体释放、页面恢复、摘要清除和请求字段。interviewVoices使用固定静音WAV验证音色、试听和单次慢放的选择与请求顺序。需要真实音色时，在已安装上述模型的实例中分别试听。
