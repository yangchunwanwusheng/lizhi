# 模拟面试形象与音视频

## 荔夏和闻枝

两位均为砺知模拟面试的原创虚构角色。使用OpenAI图像生成工具创作荔枝主题的彩色人物原画，保留原始透明通道。角色未使用真人肖像或任何现有游戏角色、标识和模型。

- 荔夏使用红果、白玉与荔枝花的意象，原画在interviewer/lixia.png。
- 闻枝以青叶、墨绿和金色为主题，原画在interviewer/wenzhi.png。
- 浏览器将正面原画作为曲面角色的纹理。头颈、下颌和发丝有独立的骨骼与关节，叠加动态眼睑、唇形和口腔。角色面向正面构图，不支持任意角度转身。WebGL不可用时提示静态模式。
- 形象与普通话音色分开选择。临场练习默认只观察用户自己的表达，只有选择数字人对话才会加载这些形象。

## 渲染与口型

| 组件 | 用途 | 许可 |
| --- | --- | --- |
| [Three.js](https://github.com/mrdoob/three.js) | WebGL渲染、骨骼与曲面 | [MIT](./Three-MIT.txt) |
| [HeadAudio](https://github.com/met4citizen/HeadAudio/tree/9f7654914559cf3beaf731117d2efa91958ef640) | 仅对面试官的合成音频估计口型 | [MIT](./HeadAudio-MIT.txt) |
| [pinyin-pro](https://github.com/zh-lx/pinyin-pro) | 本机比对候选人材料与听写词汇的读音 | [MIT](./pinyin-pro-MIT.txt) |

HeadAudio采用该提交dist目录下的headaudio.min.mjs、headworklet.min.mjs和model-en-mixed.bin，随项目分发时更名为headaudio.mjs、headworklet.js和visemes.bin。该模型用英语素材训练，中文口型是估计值。激活减少动态效果后保留说话口型，关闭大幅头部动作与视线偏移。

麦克风流不进入口型模型。数字人的倾听动作不输入成绩或选择题目。用户选定发送的画面走独立的WebRTC通道。
