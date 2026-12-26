# 大家写的误解规则

一条规则一个目录，目录名就是规则的`id`：

```text
strip-substring/
├── rule.json     代码写成什么样，别人会以为是什么样
└── samples.py    三个左右的函数，用来检验它
```

默认不启用。想用哪条，出题时带上它：

```shell
mindiff --lang zh 你的文件.py::函数名 --rules rules/strip-substring/rule.json
```

## 加一条

1. 照[写一条误解规则](../README.md#写一条误解规则)写好`rule.json`。`belief`写别人以为它会怎样，`fact`写实际怎样，一句话说完。有英文就补上`belief_en`和`fact_en`，想署名就写在`origin`里。
2. 在`samples.py`里写三个左右的小函数，都用到这种写法，做的事各不相同。只用标准库，不从别的项目里抄。
3. 检验：

   ```shell
   uv --directory packages/mindiff run mindiff --lang zh learn rules/你的规则/rule.json --corpus rules/你的规则
   ```

   四项都过、最后一行是“收录”，就可以提PR。第二项过不了，多半是程序造出来的输入分不开两种想法：给参数写上默认值，或者换一两个函数再试。

CI会把这里的每一条都重新检验一遍，引擎改了以后也一样。哪天过不了，就先修，修不好再拿掉。
