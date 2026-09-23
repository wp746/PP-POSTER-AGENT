# 聚合接口与来源

## v0.2 工作台云雾单模型路径

工作台只配置云雾图像模型。带参考图的请求走 JSON `/images/edits`，每张图放在 `images[].image_url` 完整 Base64 Data URL；纯文字走 `/images/generations`。公开的 [云雾 gpt-image-2.5 编辑接口](https://s.apifox.cn/apidoc/docs-site/5427167/api-513297453) 不能替代当前账号实测。2026-09-23 账号 `/models` 没列出 2.5，一笔实际编辑返回 HTTP 503 且结果未知；因此不要把工作台显示的模型名称解读成可用认证。旧 CLI 双角色供应商合同在下文仅作兼容记录。

核查日期：2026-09-05。未调用用户真实账号，未复制旧项目私有配置。

- GPT Image 2 官方支持生成/编辑，本核心使用 `/images/generations` 和 multipart `/images/edits`，不把它当文字对话模型；不传 `input_fidelity`。[OpenAI 图像指南](https://developers.openai.com/api/docs/guides/image-generation)
- SiliconFlow 官方使用 `https://api.siliconflow.cn/v1`、`/chat/completions`，图像可以 URL/base64 传入；实际模型 ID 由当前账号选择。[官方视觉说明](https://docs.siliconflow.cn/docs/userguide/capabilities/vision)
- Yunwu 官网说明 OpenAI-compatible API 与不同组别。`https://yunwu.ai/v1` 是可修改的预设；实际模型、组别、参数与同步返回需本次 job 验证，营销承诺不是 SLA。[官网](https://yunwu.ai/)

同平台实际提供图像和视觉模型时可一把 Key 绑定两角色。只有其中一类能力时补另一通道。

base_url 含实际 API 前缀，必须 HTTPS，不含 userinfo/query/fragment。请求不跟随重定向、不回显错误正文；结果 URL 单独 GET，不携带 API Key。拒绝本机/私网目标，不自动读取环境代理凭据。对明确的可信供应商进行配置，不能把任意第三方 URL 作为 API 根。

V1 不抓取正文网页，由宿主研究工具完成。受保护/跳转下载或自定义异步格式会显式失败；不把 Key 转发 CDN。记录模型、请求 ID（可用时）、真实尺寸、父参考/产物哈希、用量（可用时）与错误。模型列表成功不代表真实编辑通过。

支持显式 allow_fake_dns：仅对当前配置的供应商域名允许代理 198.18.0.0/15 映射，仍验证原域名 TLS，并固定已检查的 IP 防止二次 DNS 换址。不允许回环、其它私网或任意结果 URL 继承该例外。默认关闭。
