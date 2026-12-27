# Web 控制台综合审核剩余问题修复记录（2026-12-27）

对应本轮综合审核报告（H1–H5、M01–M84、L01–L26；报告为工作区外临时文档，不随仓库分发），范围 `refactor/web-overhaul` 工作区。H1–H5 已在提交前项中完成，本记录汇总随后逐条处置的 M/L 修复。

## 改动与回归

- 设置、认证与安全（M01–M11、L01–L05）：设置长文本/secret 只渲染安全控件；布尔值统一解析 `1/0`；secret 当前值/预览/清除按 `is_set`/`clear` 语义，preview 支持 `clear`；secret `rev` 改 keyed HMAC；`AGENT_2FA_SECRET_FILE` 仅允许专用文件且损坏文件 fail-closed；`AGENT_WEB_TOKEN` 拒绝非 ASCII/空白/控制字符；设置页 `settings=null` 降级与 cluster 清除/跨簇搜索；所有写面与登录审计统一真实客户端 IP，`AGENT_WEB_ALLOW_CIDRS` 与可信代理解析口径一致；`LLM_MODEL` 的 `@端点` 全链路脱敏；`unknown` rev 一律按过期拒绝；非对象 JSON 422、浮点 nan/inf 校验。
- 调度、Cron 与 Nudge（M12–M32、L02、L04、L07–L10、L23、L25）：Web/QQ/tick 共享 per-job 原子 admission 与拒绝不确定/运行中重跑；sidecar 写入失败回滚；提醒任务级时区持久化与迁移 `0002_schedules_tz`；一次性提醒/`/cron add` 语义与校验统一；`JobsError` 包装、IANA 时区校验、坏条目写保护；删除清理 sidecar 与 generation revision；提醒取消 CAS/stale 409；tick 发送前复核；Nudge 告别阈值、env 覆盖文件基线、uncertain 锁定、生成期间撤权/并发、目标规范化、camelCase 脱敏、params 保留/清空/替换；Cron 本地 uncertain/running 清理、stale 锁复位、默认/任务时区不硬编码；`下下周`、闰年推进、布尔/溢出边界；空 session 双存储一致。
- MCP、人格与 Provider（M07、M33–M50、L01、L14、L25）：MCP 换端点要求所有旧非空 header/env/token 显式重绑或清除，前后端敏感规则统一；revision 改 keyed HMAC；兼容旧版 `endpoint`、两段确认测试与 stdio 同意；测试探测使用隔离 DraftStore 并移出写锁；聊天内 MCP 保存复用护栏并做版本复核；确认摘要规范化隐藏凭据；transport 字段双向归一；编辑器 env/clear_env、args JSON 数组、disabled 测试副本；Persona 删除改前备份、重复 name/错名/坏文件 fail-closed、frontmatter 导入、CAS；搜索 endpoint 清空视为端点变更，Provider nullable/校验/clear_key 与 new key 互斥、preview 补 endpoint、revision keyed HMAC；Model/Persona 轮询失败保留草稿与 busy/stale 保护。
- 备份、恢复与日志（M51–M61、L06、L11–L13、L26）：备份/日志 lstat 拒 symlink、同 fd 打开校验，删除复用 sidecar 清理；文件身份加入内容摘要并绑定 verify 缓存；跨平台文件锁/Windows 兼容；恢复输出有界尾部缓冲；解压/单行上限与 verify 超时；归档坏行跳过并计失败，CLI partial 非零退出；日志超长行/轮转代际 generation/offset/CRLF/level 校验/下载 no-store；删除失败保留数据；增量游标避免超大单行卡死。
- 前端架构与功能页（M62–M84、L06、L15–L22）：登录深链安全恢复；sessionStorage 写失败内存回退；2xx 异常响应、401 body 失败仍触发登出、请求超时；RxJS 轮询在隐藏后恢复；`createBrowserRouter` + NavigationGuard，全部编辑器接入 dirty 路由/关闭拦截；焦点陷阱补全与嵌套 opener 恢复；移动底栏安全间距、触控 ≥44px、移动 Drawer 全屏；Toast portal 到 `#root` 外并支持队列清理；Tooltip 真实触发控件绑定与视口翻转；title/焦点更新；E2E 覆盖关键旅程；Memory 时间轨道、Overview 历史预算与按模型/路由明细、Backup checksum 枚举文案、Speech gate 与真实可写文案、Provider/Persona/MCP/Cron/Nudge 页面状态与错误映射；日志 generation 增量、文件流式落盘与跨页下载错误感知。
- 工程与文档（L24）：跨平台 `check:generated` 包装脚本、`sync_web_page.py` 显式 LF、`.gitattributes`、`.dockerignore` 排除 web/node_modules、`check_review_docs.py` 编码与用法更新、API 契约补充（真实 IP 白名单、非对象 422、日志 generation、MCP 全量旧 header）、README 计数、BACKLOG 过期 Windows 口径、计划文档计数与产物记录更新；全仓补齐 Windows 缺失 `fchmod`/`O_NOFOLLOW`/`fcntl` 保护。

## 验证边界

verified：`npm run typecheck`、`npm run lint`、`npm test`（34 文件 / 319 用例）、`npm run build`（`dist/index.html` 766.61 kB，gzip 215.99 kB）、`npm run check:generated`、`npm run test:e2e`（34 用例）通过；`uv run --no-sync ruff check`、`ruff format --check`、`pyright agentcore`（0 errors）、`git diff --check` 通过。Python 全量默认套件与文档计数由 `scripts/check_review_docs.py --write-stats` 实测更新（见 `BACKLOG.md` 顶部计数块）。

说明：本机未配置 `TEST_DATABASE_URL`，PG 契约、迁移与 CAS 用例本地跳过，由 CI 独立 PG job 复验；未连接生产库或生产服务。Windows 兼容为模拟/静态检查，未在 Windows 实机运行。E2E 使用本地模拟 API。
