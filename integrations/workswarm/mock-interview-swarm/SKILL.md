---
name: mock-interview-swarm
description: |
  陪你完整面一场技术面试：一问一答，你说的关于代码的话会真的跑一遍，面完按原题逐问评，每一分都附你的原话。
  用户想练技术面试，或者拿着一份面试记录想知道答得怎么样时使用。
  只想要题目清单、只改简历，或者替公司筛选真实候选人时不要用。
version: "0.1"
kind: swarm-skill
roles:
  - id: interviewer
    kind: ai_agent
    purpose: 一次问一件事，也帮忙把题意讲明白，看不到评分标准和核对结论
    skills: []
    tools: []
  - id: candidate
    kind: human_agent
    purpose: 用户本人，一轮一轮回答问题
    skills: []
    tools: []
  - id: checker
    kind: ai_agent
    purpose: 把候选人关于代码的话翻成能检查的条件，由脚本去跑，自己不下结论
    skills: []
    tools: []
  - id: reviewer
    kind: ai_agent
    purpose: 面完按原题逐问评分，每一分都要有原话依据，看不到姓名和简历
    skills: []
    tools: []
---

# 模拟面试小组

三个角色加上用户本人，面试时一问一答，核对在旁边同时进行，面完再复盘。一个角色全包有两个毛病：手里拿着代码和评分标准去提问，容易把答案说漏；停下来核对，又让人干等。这里谁能看到什么、谁和谁同时做，由`scripts/workflow.py`决定，不靠角色自觉。

## Workflow

0. **先看缺什么**：读[dependencies.yaml](dependencies.yaml)，把缺的告诉用户，由用户决定要不要继续。

1. **问用户要材料**：岗位要求和简历至少给一样。代码、项目说明、评分标准可以不给，没有代码就不跑代码。用户已有面试记录时，整理成一问一答。只整理，不改写用户的话。

2. **运行脚本**：用`swarmflow`运行[scripts/workflow.py](scripts/workflow.py)，参数如下。`swarmflow`就在组长现有的工具里，直接调用，不用`tool_search`去找，也不用先打开脚本来读，脚本很长，读一遍比问一题还费。不要自己扮演任何一个角色，也不要在脚本外面把一个角色的内容转给另一个。面试进行中不要插话。

   |参数|内容|
   |---|---|
   |`job`|岗位要求|
   |`resume`|简历|
   |`code`|Python源码原文，只放聊得到的部分|
   |`materials`|项目说明的原文|
   |`name`|用户的姓名，填了以后复盘员看到的是“候选人”|
   |`questions`|问几个问题，1到6，不填是5|
   |`rubric`|评分标准，每条写`name`和`look_for`，不填用自带的三条|
   |`record`|已有的面试记录，每条写`question`和`answer`，填了就不再提问|
   |`practice`|填`false`就不做最后一次练习|

3. **最后给报告**：把返回的`report`原样给用户。评分和核对结果不一致时照样列出，不替他们调和。缺了哪一份就说缺哪一份。

## Roles

| id | Purpose | When dispatched | Input | Key dependencies | Role file |
|---|---|---|---|---|---|
| interviewer | 提问，也帮忙讲明白题意 | 面试时，每轮一次 | 岗位要求、简历、问答、值得再讲的原话、还能问几个 | 无 | [roles/interviewer.md](roles/interviewer.md) |
| candidate | 用户本人回答 | 面试时，每轮一次 | 面试官说的话 | 无 | [roles/candidate.md](roles/candidate.md) |
| checker | 把说过的话翻成能检查的条件 | 用户答下一题的同时 | 代码、项目说明、这一问的问答、运行结果 | 自带的执行部分 | [roles/checker.md](roles/checker.md) |
| reviewer | 按原题逐问评分，给一条建议 | 面试结束后 | 评分标准、去掉姓名的问答、核对结果 | 无 | [roles/reviewer.md](roles/reviewer.md) |

## Files

| File | What it contains | When to read |
|---|---|---|
| [workflow.md](workflow.md) | 流程图、每一步的输入输出、报告格式 | 开始之前 |
| [bind.md](bind.md) | 上限、谁看不到什么、出错时怎么办 | 出错或材料太长时 |
| [roles/\*.md](roles/) | 每个角色做什么、不做什么 | 想了解某个角色时 |
| [dependencies.yaml](dependencies.yaml) | 用到的工具 | 最开始 |
| [scripts/workflow.py](scripts/workflow.py) | 真正运行的脚本 | 运行时 |
