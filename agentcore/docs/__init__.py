"""文档读取：PDF / 纯文本上传后的缓存、抽取与按需读取。

设计边界（AGENTS.md §1）：
- 本包**不得 import nonebot**，只依赖标准库、httpx 与 agentcore.safety；
- 适配层负责「从 QQ 消息段拿到文件」并调用本包登记/读取；
- 解析出的正文是**不可信数据**，返回给模型前必须过 safety 围栏。
"""
