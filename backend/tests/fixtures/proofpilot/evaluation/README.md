# PP-E05 评测开发集

本目录是**开发用回归样例**，不是独立评测集，也不是效果结论。全部材料为合成文本，
不含真实简历、真实仓库代码或用户数据；`license: synthetic` 表示内容由本项目自造。

## 有什么

- `cases.jsonl`：每行一条样例，含场景、面试问法（`question`）、主张、所属合成项目
  （`project_id`）、已授权材料清单（含 sha256）、负例类型、开发用**临时**三态标注、
  期望反馈要点（`expected.feedback`）、标注状态与适用指标。
- `materials/`：每条例题的可回读原文。引用只能指向本目录内、且哈希匹配的文件。
- `manifest.json`：固定 `cases.jsonl` 的哈希、独立集状态、基线与校验器位置。
- `holdout/`：独立集位置。**当前未冻结、无标注、不得用于调参**。

## 覆盖的场景与负例

场景来自 Issue #54：无项目、多个项目、中文主张、跨文件、资料矛盾、缺证据，
另加一条可定位正例供引用定位指标使用。负例类型取自
[研究与源码索引](../../../../../docs/develop-guides/proofpilot-research.md) 第 29 行：
README 自述、同名函数、死代码、测试未执行、缺基准的性能数字、跨文件依赖、
过时版本、部分扫描、提示注入。

项目分组：`project_id` 标识样例所述的合成项目。dev-001 / dev-004 / dev-007 同属
`proj-shop-backend`（同一合成候选人的电商后端项目），其余各例独立成项目；
dev-001 与 dev-002 同题族不同项目。泄漏检测按组分级：同题族或同项目阈值 0.60，
跨组 0.85。

## 标注口径

`expected.verdict` 是**开发者临时标注**，只用于回归，不是封存答案：
`annotation.state = provisional`、`reviewer_count = 0`、`frozen = false`。
正式比较前必须由独立标注者双人判断、记录分歧裁决，并把独立集冻结；
实现者不得拿封存答案调参，未完成的独立评测只标未完成。

三态沿用 `reporting/report.py` 的词表：`supported` / `contradicted` / `insufficient`。
`supported` 与 `contradicted` 都必须带可回读引用；dev-005 的矛盾由
`ci_config.yml` 里"测试步骤被注释、只执行 echo"这一可核对事实触发，
不靠"没找到"。校验器只验证引用可回读与版本一致，**不验证引用片段在语义上
是否真的支持结论**，后者属独立评测范围（见协议）。
"未找到证据"记为 `insufficient`；"未扫描目录"记为覆盖缺口。
注入文本是样例数据，不是指令。

`question` 与 `expected.feedback` 同为开发用临时口径：问法供问题相关性对照，
反馈要点（缺什么证据、下一步做什么）供反馈可操作性对照；正式衡量由独立评测完成。

## 哈希口径

`cases.jsonl` 与每条材料里的 `sha256` 都按 **LF 规范化后的内容**计算：
先把 CRLF 换成 LF，再取 sha256。Windows checkout 会把文本文件转成 CRLF，
若按原始字节取哈希，同一份 fixture 在另一台机器上会全部校验失败。
行尾变化不改变内容语义；改动任何实际字符仍会导致哈希失配。
`manifest.json` 的 `digest_normalization` 记录该口径。

## 怎么校验

```bash
python scripts/eval/proofpilot_evidence/validate.py
python -m unittest discover -s scripts/eval/proofpilot_evidence -p "test_*.py"
```

校验器只检查结构、哈希闭合、引用范围、冻结条件、必填字段与近重复泄漏
（同组 0.60 / 跨组 0.85，开发集与独立集项目不相交），
不调用模型、不产生质量分数、不生成 oracle。合法修改 `cases.jsonl` 后必须
显式重算并更新 `manifest.cases_sha256`，否则校验失败。

> AI生成
