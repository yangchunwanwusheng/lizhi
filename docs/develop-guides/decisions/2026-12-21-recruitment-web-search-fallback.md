# 招聘链接直读失败后的联网搜索兜底

试用中 boss直聘列表页与 GitLink 页面无法直读：现有 `public_page.fetch` 是原生 HTTPS 单页抓取，无 Cookie 与 JS 渲染，反爬壳页与纯前端渲染页都提不出正文，只能让用户手工粘贴。问题记录于 #75。

决定：`/studio/dossiers/page` 直读失败后做一次联网搜索兜底。搜索词优先取链接自带参数（如 zhipin 的 `query`），其次取用户填写的岗位与公司提示，两者都没有时不兜底并维持原有 422。搜索走百炼原生文本接口 `text-generation/generation`（`forced_search` + `enable_source`），默认模型 `qwen-flash`，可用 `STUDIO_SEARCH_MODEL` 覆盖、`STUDIO_WEB_SEARCH=0` 关闭；响应整理为 `kind: "search"` 的网页材料，正文附来源链接。前端不自动改写目标：Profile 场景进入"网页材料"由本人选择用途并展示来源，CandidateSheet 场景强制走"确认替换"并展示来源。

替代项：逐平台写反爬适配脆弱且维护成本高，先不做；compatible-mode 的 `enable_search` 能生成有依据的回答但不返回来源链接，不满足"可核对"要求；Responses API 带 `web_search` 工具实测超过 90 秒未返回，不适合页面读取等待。qwen3.8-flash 在原生纯文本接口会报 `url error`（多模态通道模型），这是默认模型选择 qwen-flash 的原因。

后果：搜索按百炼价目计费（turbo 约 3 元/千次，模型 token 另计），由账号承担且不可设上限，与现有云整理、语音同策略；搜索结果属草稿素材，进入档案前必须经本人确认，不自动升级为可引用证据，与 `model_context.py` 的来源准入规则一致；页面读取总耗时在直读失败时最多增加约 30 秒。

验证：真实接口探针返回带引用的岗位总结与 10 条含 zhipin 详情页的来源（约 9 秒）；单元测试覆盖搜索词提取、响应解析与失败回落；集成测试用临时 SQLite 证明直读失败→兜底返回 `kind: search`、开关关闭→维持 422、未登录拒绝；壳页与过短回答不会被误报为读取成功。

搜索渠道可切换：`STUDIO_WEB_SEARCH_PROVIDER=tavily` 时改走 Tavily 免费档（每月 1000 次，不绑卡，国内可直连，已实测 401 鉴权往返）。该渠道直接返回带来源的原始摘要，不做模型改写，零额外费用、无编造面，代价是摘要粒度粗于百炼的整段总结；默认仍为百炼。完全免 key 的方案（DuckDuckGo 抓取、公共 SearXNG）在国内不可达或随时失效，不纳入。
