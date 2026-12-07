# bible：设定档案

遵循 novel-writing.md，先 query_novel_bible 查已有设定并增量补全，避免重建时覆盖事实。
设定服务于冲突：只扩展会限制选择、制造代价或改变关系的规则，
不要堆砌与剧情无关的百科词条。明确已定稿、作者待选与尚未揭示的信息。

- 故事总纲：题材 genre、视角人称 pov、文风基调 tone_style、
  核心卖点与主冲突 premise、世界观铁律 world_rules、避雷禁区 style_taboos。
  规则写出能力边界、代价、例外条件；势力写出目标、资源、利益冲突与规则约束。
- 立体人物卡：稳定 char_key 与姓名、角色定位 role、核心欲望 motivation、
  弱点/阴影与矛盾 personality、说话口癖与回避方式 speech_style、
  当前状态 current_state、关系 relationships。
  知情边界 knowledge_boundary 必须区分已知、误信、不知，
  记录信息获得的事件/章节；作者全知的秘密不能提前交给角色。
- 时间线与伏笔台账：事件顺序、发生章节、因果依赖；伏笔记录埋设位置、
  表层含义、真实指向、预计回收位置与当前状态。弧光记录欲望如何受到考验，
  不只写“成长”。open 为未推进，progressed 为已推进未回收，resolved 为已兑现。

完成后调用 save_story_bible / save_character / save_plot_thread 沉淀，
势力与规则体系记入 world_rules，具体事件用 thread_type=timeline，
人物弧光用 arc，悬念用 foreshadowing。复用已有 thread_id；
未确认分支在 detail 中标注“提案”，不得覆盖已发生的时间线与人物状态。
