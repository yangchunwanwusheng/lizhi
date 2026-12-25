# 输出里每个字段是什么意思

每条命令往标准输出写一段UTF-8的JSON。先看`status`。`error`的退出码是2，其他都是0。

|`status`|意思|
|---|---|
|`question`|有一题等他回答|
|`done`|答完了，这是结论|
|`cannot_ask`|这个函数问不了|
|`stopped`|已经停掉，进度文件删了|
|`error`|命令没走成，进度没有变|

## 有题要答：`question`

|字段|意思|
|---|---|
|`session`|进度文件。后面每条命令都要带上。不要打开|
|`file`、`function`|问的是哪个文件里的哪个函数|
|`question.number`|第几题。交回答时写在`--question`后面|
|`question.note`|有些题才有。这题和前面哪题的情形一样、差在哪，先说给用户听|
|`question.when`|这一题的情形，几条同时成立|
|`question.shared`|有些题才有。每个选项都有的一长段动作只在这里写一次，选项里写成“（同一段）”|
|`question.options`|选项，`letter`是字母，`text`是内容。都来自真实运行，最后一个总是“以上都不是”|
|`say`|可以直接发给用户的文字|
|`also_changed`|用`--diff`时，别的改动过的函数|
|`skipped`|用`--diff`时，排在前面但问不了的函数和原因|
|`answered`|用`status`命令时，已经答了几题|

这时的输出不含答案，也不说前面几题对不对。

## 结论：`done`

|字段|意思|
|---|---|
|`result`|`gap`找到差在哪一行，`aligned`问到的都对得上，`unclear`说不清|
|`sure`|只在`gap`时有。`false`表示只是最可疑的一行|
|`line`|差在文件的第几行|
|`you_thought`、`actually`|他以为的，和实际的|
|`diff`|减号是他以为的写法，加号是现在的代码|
|`questions`|每题的情形、他的回答`you_said`、真实结果`really`、是否一致`same`|
|`stale`|`true`表示出题以后文件又改过，行号可能对不上|
|`say`|可以直接发给用户的文字|

## 出错：`error`

|`code`|怎么办|
|---|---|
|`old_python`|换Python 3.11或更新|
|`usage`|命令写得不对，按`say`里说的改|
|`no_function`|没写函数名或写错了，从`functions`里挑一个|
|`unreadable`|文件打不开，或者编码不对|
|`no_git`、`git_failed`、`no_change`|从改动里挑函数时，没有git、版本不存在，或者没有改动|
|`bad_choice`|没看懂回答，`question`里有现在这一题|
|`wrong_question`|题号对不上，多半是重复提交，这次没有记下|
|`finished`|已经答完了，用`status`看结论|
|`no_session`、`bad_session`|进度文件不在了，或者不是这个Skill存的，重新开始|
|`no_engine`|包不完整，重新安装|

## 一段真实的结论

对[示例函数](example.py)依次回答`A`、`A`、`A`，也就是记成了“出错就重试”。下面省去了`questions`、`say`、`file`和`session`。

```json
{
  "status": "done",
  "result": "gap",
  "function": "call_model",
  "sure": true,
  "line": 9,
  "you_thought": "任何异常都会在这里被接住",
  "actually": "只接住`TimeoutError`，其他异常直接抛出",
  "diff": [
    "         try:",
    "             return await client.post(\"/v1/chat\", json=payload, timeout=10)",
    "-        except Exception:",
    "+        except TimeoutError:",
    "             if attempt == attempts - 1:",
    "                 raise"
  ]
}
```
