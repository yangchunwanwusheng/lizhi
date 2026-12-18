# 规则差异选例

面向Agentic Hub的独立Skill。与Studio共用单参数输入选择器，输入是已知样例、独立函数和一条待确认的解释。输出是新的提问输入或未决状态。原函数和表达式只按受限语法做静态推演，工具不执行用户提供的程序。使用和边界见[Skill说明](hub/SKILL.md)。

从完整仓库根目录运行。将下面路径换成新的本地目录，打包目标放在源目录之外。准备阶段显式复制生产选择器、入口、示例、说明和许可证，运行阶段仅需Python标准库。

```shell
python services/jiuwen/rule-contrast/prepare_hub.py /tmp/contrast-src
agentichub validate /tmp/contrast-src/rule-contrast
agentichub pack /tmp/contrast-src/rule-contrast --output /tmp/contrast-release
python -B /tmp/contrast-src/rule-contrast/scripts/select_input.py /tmp/contrast-src/rule-contrast/references/example.json
```

建议先运行[独立打包测试](../tests/unit/test_rule_contrast_skill.py)，再检查压缩包内的文件与源目录完全一致。打包不会发布。与[执行回执复核](../receipt-review/README.md)串联时，选择输入、确认主张、冻结预测、授权执行与核对回执分别留证。原样例和新输入应使用不同的检查摘要。
