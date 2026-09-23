# Poster Studio 设计与验收说明

设计参考是用户提供的 [awesome-design-md](https://github.com/voltagent/awesome-design-md) 中 Apple 设计规范的留白、清晰层级与内容优先原则。网页上的轻透顶栏和表单层使用 CSS `backdrop-filter`、边框高光及低对比阴影，是 Web 近似效果，不宣称为 Apple 平台原生 Liquid Glass。背景保持暖中性色，视觉焦点留给海报画布；减少动态效果与透明效果均有系统偏好回退。

工作台只有一个创意需求输入、一个可添加最多六张图的上传区、一个风格选择区。第一张美食图是主体原图，其他图只作补充参考。活动允许纯文字或多图。云雾同一图像模型分别走 `/images/generations` 与 JSON `/images/edits`，后者使用 `images[].image_url` 数据 URL。实际模型 ID 由账号配置，默认展示的 `gpt-image-2.5` 只是待账号核实的候选名称。

美食当前为试产流程：A 摄影母版请求 → 真实看图确认 → B KV 请求 → 真实看图确认。页面的“看图通过”是用户/宿主对当前图的人工判定，不是独立视觉模型证书。A、B 各次请求先记录为 `OUTCOME_UNKNOWN`，保存原始响应后才下载回图；失败不会自动重发。每个 job 最多两次生成请求。活动为单张 KV 试产，同样要求看图。参考图和用户简报保存在本地忽略的 `projects/studio`，密钥只在 `.local/studio-provider.json` 或已有本副本试产配置中读取，不回显给浏览器。

CLI：`.venv/bin/poster studio --port 8765`。仅绑定回环地址。浏览器访问 `http://127.0.0.1:8765`；跨宿主可由其浏览器打开这个本地工作台，生产仍由同一 Python 包执行。
