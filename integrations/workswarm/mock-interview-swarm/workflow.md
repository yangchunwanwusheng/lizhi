# Workflow: 一问一答，旁边核对，面完复盘

## Overview

```mermaid
graph LR
  A[主持人：收材料] --> B{有面试记录吗}
  B -- 没有 --> C[interviewer 提问]
  C --> D[candidate 回答这一问]
  C --> E[checker 核对上一问，脚本去跑代码]
  D --> F{还有问题吗，最多6问}
  E --> F
  F -- 有 --> C
  F -- 没有，核对最后一问 --> G[reviewer 按原题评]
  B -- 有，逐问核对 --> G
  G --> H[candidate 再练一次，不计分]
  H --> I[脚本合成报告]
  I --> J[主持人原样转交]
```

## Detailed Steps

### Step 0 — 先看缺什么

- **Executor**: 主持人
- **Input**: [dependencies.yaml](dependencies.yaml)
- **Action**: 核对依赖。这个技能不用另装东西
- **Output**: 缺少的部分
- **Serial / Parallel**: 串行
- **Quality gate**: 有缺少时由用户决定要不要继续

### Step 1 — 面试

- **Executor**: interviewer和candidate
- **Input**: 岗位要求、简历、问答、值得再讲的原话、还能问几个
- **Action**: 面试官问一件事，用户回答。没听懂就换个说法，卡住了就给个方向，都不算新的一问，每问最多帮两次
- **Output**: 一问一答的记录，给过方向的那一问会标记
- **Serial / Parallel**: 一轮接一轮，和Step 2并行
- **Quality gate**: 最多6问。连着两次没有回答就提前结束。一个回答都没有就停，不评分

### Step 2 — 核对

- **Executor**: checker翻成条件，脚本运行并下结论
- **Input**: 代码、项目说明、一问的问答
- **Action**: 用户答下一题的时候，把上一题的话翻成条件去跑。对不上时把反例给核对员看一次，确认是原话说的那种情形，再跑一次才算对不上
- **Output**: 对得上、对不上或说不准，附运行结果和能重现的调用
- **Serial / Parallel**: 和Step 1并行，面试官不等它。对不上的原话在结果回来之后的下一问交给面试官，只给原话，不给结论
- **Quality gate**: 原话必须能在回答里找到。条件里的次数必须是他说过的，没有提到的参数按默认值算。看过结果之后不能改“应当看到什么”。没有跑成就是说不准

### Step 3 — 复盘

- **Executor**: reviewer
- **Input**: 评分标准、去掉姓名的问答、核对结果
- **Action**: 按原题逐问评分，给一处最该改的、一次练习、一道复测题
- **Output**: 逐问评分
- **Serial / Parallel**: 串行
- **Quality gate**: 每一分都要能在那一问的回答里找到原话，找不到的由脚本改成不评

### Step 4 — 再练一次

- **Executor**: candidate
- **Input**: 最该改的一处和练习
- **Action**: 用户看过建议再答一次，可以跳过
- **Output**: 标记为看过建议的回答
- **Serial / Parallel**: 串行
- **Quality gate**: 不计分。给的是面试记录时跳过这一步

### Step 5 — 最后给报告

- **Executor**: 脚本合成，主持人转交
- **Input**: 前面各步的结果
- **Action**: 脚本按固定格式合成，主持人原样交给用户
- **Output**: 这场面试的报告
- **Serial / Parallel**: 串行
- **Quality gate**: 缺少的部分写在最前面，不补写

#### Final Report Format

```markdown
# 这场面试的报告

**缺少：……。**（没有缺少就不写）

## 逐问来看
第几问：原题
- 几分或不评，看过提示的会注明。理由
- 依据是你说的：“原话”

## 说过的话对不对得上
- 对得上、对不上或说不准（怎么核对的）：“原话”。运行结果，可以怎样重现

## 最该改的一处

## 看过建议之后又答了一次

## 下次单独复测

## 说明
```

## Acceptance Criteria

- 核对和复盘都在。少一份就写明缺少哪一份。
- 每个分数都附那一问里的原话。
- 关于代码的结论都来自运行结果，没有跑成的写说不准。
- 看过提示或建议之后的回答有标记，不算独立答出。
