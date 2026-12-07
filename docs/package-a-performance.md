# 套餐 A 性能优化结果

## 状态说明（2026-12-06）

下方数字、表格和验证清单是 Package A 原始落地时记录的历史基线测量，不是当前 CI gate，也不表示当前仓库测试在未重新运行的情况下全部通过。

`benchmarks/bench_*_package_a.py` 与 `node tests/memory_graph_perf.cjs --benchmark` 是独立测量脚本；提出新的性能结论前，必须在目标环境重新运行，并记录 commit、Python、PySide6/Qt、SQLite 和 Node 版本。

`pyproject.toml` 现在定义了 `dev` 可选依赖组（`pytest`、`hatchling`），同步/锁定后可用于可复现的测试执行；本文件不会把当前 `uv.lock` 描述为已经包含这些开发工具。

本次改动保持现有 Qt 槽签名、WebChannel JSON 字段、排序规则和 `start_request()` 中 `publish()` 先于 `worker.start()` 的同步顺序。基准环境为 Windows 11、Python 3.12.10、SQLite 3.49.1；图谱基准使用 Node v24.16.0。前后数据和原始日志保存在 `.fireflycw/package-a-baseline/`。

## 实测对比

### 会话存储、payload 和历史消息

固定数据：1000 个项目、10000 个会话、100000 条消息，当前会话 2000 条消息、4000 个附件；历史消息基准为 300 条。

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| `payload()` 中位耗时 | 1622.295 ms | 128.086 ms |
| `messages()` 中位耗时 | 15.154 ms | 7.143 ms |
| 消息查询计划 | `SCAN messages` | `SEARCH ... USING INDEX messages_conversation_id` |
| journal mode | `delete` | `wal` |
| 历史重复 render 中位耗时 | 89 ms | 1.5 ms |
| 重复 Markdown 调用（7 次） | 2100 | 0 |
| 首条历史消息节点是否保留 | false | true |

基准文件：`conversation-before.json`、`conversation-after.json`。旧版前端脚本受当前工作区已有设置页 DOM 改动影响，基准只替换消息渲染段；真实 WebEngine 的 `test_keyed_history_skips_markdown_and_preserves_nodes_and_controls` 与既有 live/history 测试均通过。

### 文档审视

| 场景 | 优化前 | 优化后 | 降幅 |
|---|---:|---:|---:|
| 6000 段 `parse()` | 108.733 ms | 11.179 ms | 89.72% |
| 12000 段 `parse()` | 406.358 ms | 22.899 ms | 94.36% |
| 1001 行重复文本 `_change()` | 189.999 ms | 89.373 ms | 52.96% |
| 5001 字符大 hunk `_change()` | 2324.824 ms | 0.036 ms | >99.99% |
| 批量接受 100 文件 | 583.712 ms | 7.663 ms | 98.69% |
| 批量拒绝 100 文件 | 1655.686 ms | 1124.740 ms | 32.07% |

操作次数从批量接受的 100 次提交、101 次 payload 降为 1 次提交、1 次 payload；批量拒绝从 100 次 scan、101 次 payload、100 次提交降为各 1 次。原始数据在 `.fireflycw/package-a-baseline/review/`。

### 记忆召回和中间件缓存

固定数据为 808 个节点、800 条边、2 跳召回。

| 场景 | 应用 SQL 前→后 | 总 SQL 前→后 | 耗时前→后 |
|---|---:|---:|---:|
| 只读 recall | 1213 → 11 | 1256 → 54 | 22.818 → 16.334 ms |
| 强化 recall | 4430 → 17 | 4473 → 60 | 44.982 → 33.162 ms |
| 聊天同轮 6 次 | 7379 → 52 | 7649 → 142 | 118.459 → 37.405 ms |
| 聊天缓存命中 | 1227 → 0 | 1272 → 0 | 18.348 → 0.148 ms |
| 写作同轮 6 次 | 240 → 42 | 510 → 87 | 12.927 → 3.020 ms |
| 写作缓存命中 | 40 → 0 | 85 → 0 | 1.890 → 0.148 ms |

缓存键包含用户消息 id、查询文本、项目上下文、token 上限和数据库/WAL 文件指纹；关闭连接前后还会检查状态变化，外部写入不会复用旧注入文本。原始数据在 `.fireflycw/package-a-baseline/memory-before.json` 和 `memory-after.json`。

### 图谱布局

同一 Node 模拟画布、800×600、20 次预热后取 5 组中位数：

| 节点/边 | 优化前 tick | 优化后 tick | 降幅 |
|---|---:|---:|---:|
| 100 / 300 | 2.6395 ms | 0.9373 ms | 64.5% |
| 300 / 900 | 20.7322 ms | 7.9157 ms | 61.8% |
| 600 / 1800 | 82.4957 ms | 30.6601 ms | 62.8% |

边访问由 30000/270000/1080000 降为 300/900/1800；静止模拟 600 帧只绘制 12 帧，最终 RAF 为 0。拖拽、筛选、数据刷新、窗口和容器 resize、切回图谱标签均会重新唤醒。原始输出在 `.fireflycw/package-a-baseline/graph-rerun.txt`。

### Token 用量

固定数据为 1000、10000、100000 条当日记录；完整返回 JSON 的 SHA-256 与旧实现一致。

| 记录数 | 优化前 | 优化后 | 加速 | 查询数 | Python 返回行数 |
|---:|---:|---:|---:|---:|---:|
| 1000 | 13.436 ms | 5.957 ms | 2.26x | 1 → 4 | 1000 → 291 |
| 10000 | 100.590 ms | 29.553 ms | 3.40x | 1 → 4 | 10000 → 291 |
| 100000 | 1271.573 ms | 700.975 ms | 1.81x | 1 → 4 | 100000 → 291 |

新明细查询计划使用 `token_usage_date_created`，没有 `TEMP B-TREE`；291 行由 24 小时、6 个模型分组、60 个位置分组和最多 201 条明细组成。原始输出在 `.fireflycw/package-a-baseline/usage/`。

## 验证结果

通过：

- `tests.test_markdown_and_workspace`：10 项
- `tests.test_review_agent`：19 项
- `tests.test_thinking_window`：9 项
- `tests.test_token_usage`：24 项
- `tests.test_large_workspace_perf`：5 项
- 新增/受影响 unittest：56 项，包括会话、review、usage、图谱和 memory bridge/UI
- `node --check src/fireflyccw/conversation/web/app.js`
- `node --check src/fireflyccw/conversation/web/memory.js`
- `node tests/memory_graph_perf.cjs --benchmark`
- `git diff --check`

用户要求的五模块合并命令已运行。一次合并运行在 Qt WebEngine/Windows 环境中出现 access violation；随后按模块顺序运行全部通过，单独运行 `test_large_workspace_perf.test_writing_request_runs_review_off_gui_and_persists_real_edit` 也通过。`.venv` 没有安装 pytest；系统 Python 虽有 pytest，但缺少项目的 `langchain_core`，因此 pytest 风格的 memory 测试未用另一套不完整环境冒充通过，已用可运行的 unittest memory bridge/UI、图谱测试和专用 Node 测试覆盖。

本仓库原本已有大量未提交改动，本次只在其上增量写入套餐 A 相关文件，没有 commit 或 push。
