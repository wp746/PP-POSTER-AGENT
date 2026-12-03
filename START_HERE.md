# 从这里开始 · PP-POSTER-AGENT v0.2.0

当前推荐入口：安装后运行 `.venv/bin/poster studio`，打开 `http://127.0.0.1:8765`。填一段创意需求、上传最多六张参考图、选一种视觉方向。模型设置只使用本仓库 `.local` 内的云雾 Key 和实际图像模型 ID。美食 B 必须等当前 A 出图并经真实看图通过；云雾 2.5 当前尚未实测成功，不能把配置完成说成可稳定生产。见 [工作台说明](docs/STUDIO-DESIGN.md)。

将下面这段直接复制给 WorkBuddy、豆包工作、千万办公、Hermes 或其他宿主智能体，在已克隆本仓库的目录中使用：

```text
请接手当前目录的 PP-POSTER-AGENT。先读 AGENTS.md、README.md、docs/IMPLEMENTATION-STATUS.md 和 prompts/POSTER-AGENT.md。
遇到 P01–P27 或 AUTO 创意海报任务，先读取 styles/STYLE-REGISTRY.json 与 styles/GLOBAL-ROUTER.md；按全局语义匹配、内部机制匹配、独立艺术指导及双重QC合同执行。默认一种风格三张，手选编号和用户指定数量/比例优先。P22 是手绘寓言，暂不归类的美食衬线风格不进入 AUTO。当前工作台/CLI 未自动接入该注册表，宿主须显式读取并编译；不得宣称运行时已集成。
先确认你能读写文件、执行 Python 3.10+、查看真实图片。用隔离环境安装，不读取其它项目或宿主全局配置中的 Key。
运行 poster studio，通过本地网页只配置云雾图像接口与实际 image2.5 模型 ID；已有本副本 Key 直接使用，不在聊天或命令参数里粘贴 Key，不要求额外视觉模型。
分别报告本地工作台、模型列表与真实回图状态；配置成功不等于生图成功，不出无业务意义的测试图。
问我制作美食 KV、活动 KV 还是新增风格。从我提供的文字与图片整理当前简报，不要求我手写 JSON。
美食自主创意先读 docs/food-runtime/ADOPTION.md，按我的选择识别 A 商业摄影或 B 宣传 KV；B 必须当前 A 经我/宿主看图通过。工作台当前是人工质检试产，不能冒充完整自动 A/B 比稿内核。
锁住食物原结构、装盘和器皿；核对活动事实，先确定主题再设计；在我的授权范围内运行计划、生产和质检。
结果未知的请求不得直接重发。只有查看真实成品并完成检查才可报告成功。
如果不能执行或看图，说明缺少的能力，不伪装成完整生产。
```

先用 [README](README.md) 安装，宿主接入条件见 [PORTABILITY](docs/PORTABILITY.md)，当前边界见 [实施状态](docs/IMPLEMENTATION-STATUS.md)。详细设计按需读取：

1. [美食生产规则](docs/FOOD-PLAYBOOK.md)：主体与器皿保护、品类适配、Stage A/B、质检。
2. [活动生产手册](docs/EVENT-PLAYBOOK.md)：常见活动分类、资料提取、主题与地域研究。
3. [风格库设计](docs/STYLE-LIBRARY.md)：逐步学习、参数化、版本、兼容性、验证。
4. [AI 提示词合同](docs/PROMPT-CONTRACTS.md)：分析、创意、图像任务与质检的输入输出。

当前已实现可执行 CLI 与工程测试，真实供应商、业务图像、各宿主和持续量产仍需按 [逐步验收](docs/VALIDATION.md) 验证。不要把早期完整设计当成已实现功能清单。
