# 实现

1. 如用户明确要求直接创建独立新文件、免测试或尽量少用工具，直接写入目标文件即可，无需扫描无关仓库或执行 Git 查询；修改现有代码时，再读取相关文件与工作区约定，必要时通过 `git_status` / `git_diff` 确认已有变更。
2. 搜索目标函数的全部调用方、类型和导出；确定一次完整修改必须覆盖的范围。
3. 先用 `code_outline`、`find_symbols` 定位结构和符号；用 `code_diagnostics` 做定向静态检查，
   用 `git_show` / `git_blame` 需要时核对历史背景。文件整理使用 `move_file`、`copy_file`，
   不用手写绕过项目约束的 shell 搬运。
4. 沿用项目结构、错误处理和命名，优先标准库或已有依赖，做最小清晰补丁。
5. 不削弱输入校验、路径约束或保护数据的错误处理；不顺带格式化无关代码。
6. 需要查官方说明或素材时，用 `web_search`、`fetch_web_page`、`download_web_file`；
   图片资源用 `search_web_images`、`fetch_web_image`，工作区图片用 `show_workspace_image` 检查。
7. 启动开发服务或长测试时用 `start_background_command`，用
   `check_background_command` 查看日志，结束后 `stop_background_command` 清理，
   `list_background_commands` 确认没有遗留任务。
8. 检查差异并运行直接相关的测试或小型断言自检。验证失败先定位原因，
   不把环境缺失描述为功能通过。
9. 报告实际变更路径、行为变化、验证命令与结果；未执行的检查明确标出。
