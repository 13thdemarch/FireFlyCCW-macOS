# 排错

1. 读取真实错误、相关日志和触发入口，记录输入、预期与实际结果。
2. 用 `code_search` 沿调用链定位状态变化，再用 `code_outline` / `find_symbols`
   缩小到相关类、函数和调用方；用 `code_diagnostics` 做定向诊断。
   需要时用 `git_blame` / `git_show` 核对改动背景，不根据错误文字猜根因。
3. 建立一个可证伪的假设，用最小复现或定向检查验证；无法复现时说明证据缺口。
4. 修复共享根因并检查受影响调用方，保留原有校验与异常处理。
5. 后台服务或长测试用 `check_background_command` 查看日志，必要时用
   `list_background_commands` 确认状态、用 `stop_background_command` 停止。
   需要外部 API 或库文档时，用 `web_search` / `fetch_web_page` 核对官方说明；
   下载或查看视觉资源时用 `download_web_file` / `show_workspace_image`。
6. 重跑原复现与最小相关回归，确认既修复问题又保留正常路径。
7. 分开说明已确认根因、实际修复和仍未验证的环境条件。
