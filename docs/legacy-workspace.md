# 旧版工作区

现在的产品之前还有一版，按“一条主张、一个仓库”来组织：填一句项目主张和仓库地址，扫描源码，围绕扫描到的代码追问和做题。在网址后面加`?classic=1`可以打开。旧链接和旧数据还在用它，所以留着，不再加新功能。

新用户不需要看这一页。

## 能做什么

- 填一句主张和公开仓库地址，扫描后打开候选源码的固定提交和行号，自己核对代码是否支持这句话。
- 仓库没公开时，上传一个不超过64KiB的Python文件代替。
- 对扫描到的函数写一行`assert add_one(2) == 3`，看实际值和预期值。
- 做训练题和独立复测。每道复测题只有第一次、没看提示的提交算独立成绩。

代码在`frontend/src/App.vue`和`frontend/src/components/`。

## 本地听写

旧版的语音在浏览器里识别，不发到服务器，要先下载[Vosk中文小模型](https://alphacephei.com/vosk/models)，约42MB：

```shell
python frontend/scripts/prepare_voice.py
```

然后重新构建页面。用Docker构建时会自动下载，不需要时加构建参数`WITH_LOCAL_VOICE=0`。

## 旧版记忆的外部镜像

只有配过`JIUWEN_MEMORY_URL`的部署要看。

配了这个地址后，用户在旧版里主动保存的记忆会同时发一份到那里。用户删除时，先删本地，再请求对方删除。对方返回成功只说明收到了，不证明已经彻底删掉，要去那边核对。

|接口|作用|
|---|---|
|`GET /api/studio/memory/{mission_id}`|本地有哪些，镜像请求到哪一步|
|`DELETE /api/studio/memory/{mission_id}/{memory_id}`|删除一条。返回的`forgotten`只表示本地删了|
|`GET /api/studio/memory-cleanup`|还没确认删掉的有哪些，包括已经删除的投递|
|`POST /api/studio/memory-cleanup/{memory_id}/retry`|再请求一次|

不配这个地址，什么都不会发出去。
