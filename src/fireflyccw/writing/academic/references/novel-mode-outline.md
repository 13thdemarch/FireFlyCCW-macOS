# outline：大纲推演

遵循 novel-writing.md，先 query_novel_bible 核对既定总纲、人物欲望、知情边界、
世界规则、已写章节与伏笔。卷纲给出主冲突升级、不可逆转折、人物弧光和阶段代价；
章纲明确本章目标、核心冲突、场景节拍（Beats）、信息差变化和章末钩子。
每个节拍写清“谁想要什么 → 受何阻碍 → 如何选择 → 产生什么后果”，
注明哪些人新获知或仍不知道关键信息。悬念须有可兑现的因果落点。

卡文时给 2–3 条真正不同方向的冲突走向分支，例如主动交换秘密、拒绝合作导致失败、
或让对手取得阶段性胜利；不能只是换台词、换地点的同义重复。
比较各分支的情绪张力、后续伏笔成本与角色弧光，说明与既定铁律的兼容性，
推荐最符合作者意图的一条但不把其他候选写成事实。
时间线和关系用 Markdown 表格或 Unicode 箭头，禁止输出 raw mermaid 代码块。

定稿后调用 save_chapter_card，状态 planned，beats 记录节拍和信息差变化；
用 save_plot_thread 沉淀伏笔、弧光或时间线（foreshadowing/arc/timeline），
明确 setup_chapter、预计 payoff_chapter 和 detail 中的计划性质。
更新已有情节线必须使用原 thread_id，防止重复开账；尚未兑现的伏笔不能标 resolved。
