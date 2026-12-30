"""web routes settings 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import os
import secrets

from plugins.qq_agent_adapter.config_write import ENV_FILE_MISSING_REASON
from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """设置写面：预览 / 写入（两段确认 + TOTP + 审计）。"""

    def _masked_value(key: str, value: object, secret: bool) -> str:
        # L03：LLM_MODEL 可携带 ``@端点``，与 URL 类同口径不回显端点。
        if key == "LLM_MODEL" and not secret and value is not None:
            value = ctx.cw.redact_model_spec(value)
        return ctx.cw.masked(value, secret=secret)

    def _env_readonly_response(reason: str) -> JSONResponse:
        message = (
            "未找到 .env 文件，环境变量写面当前只读；请挂载 .env 文件，"
            "或设置 AGENT_ENV_FILE 指向 .env 文件后重启容器。"
            "config.yaml 与 Provider 写面不受影响。"
            if reason == ENV_FILE_MISSING_REASON
            else reason
        )
        return JSONResponse(
            status_code=409,
            content={
                "detail": reason,
                "reason": reason,
                "scope": "env",
                "read_only": True,
                "message": message,
            },
        )

    @app.post(f"{ctx.PREFIX}/api/settings/preview", dependencies=[Depends(_auth)])
    async def _settings_preview(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        key = str(payload.get("key") or "")
        clear = payload.get("clear") is True
        try:
            scope, spec, _normalized, file_text = ctx._validate_write(
                key, payload.get("value"), clear=clear
            )
        except ctx.cw.ValueValidationError as e:
            code = 409 if str(e).startswith("cluster_disabled:") else 422
            raise HTTPException(status_code=code, detail=str(e)) from e
        if scope == "env":
            block = ctx.cw.env_write_block_reason()
            if block:
                return _env_readonly_response(block)
        if scope == "yaml":
            import yaml

            from .config_yaml import config_path

            try:
                data = yaml.safe_load(config_path().read_text(encoding="utf-8")) or {}
                cur = data
                for part in spec.path.split("."):
                    cur = cur[part]
            except Exception:
                cur = None
            old_file = cur
            current_runtime = None
        else:
            secret = bool(getattr(spec, "secret", False))
            old_file = ctx._env_value_or_none(key)
            if secret:
                # 凭据/URL 类只回 is_set，永不回值（REVIEW-1b16fa7..9c2d3c1
                # H2：preview 曾是零 2FA 的凭据外带通道）
                old_file = bool(old_file)
                current_runtime = old_file
            else:
                if key == "LLM_MODEL":
                    if old_file is not None:
                        old_file = ctx.cw.redact_model_spec(old_file)
                current_runtime = os.getenv(key)
                if key == "LLM_MODEL" and current_runtime is not None:
                    current_runtime = ctx.cw.redact_model_spec(current_runtime)
        secret = bool(getattr(spec, "secret", False))
        return JSONResponse(
            {
                "key": key,
                "scope": scope,
                "description": spec.description,
                "kind": spec.kind,
                "current_file": old_file,
                "current_runtime": current_runtime,
                "new_value": _masked_value(key, file_text, secret),
                "clear": clear,
                "effective": "live" if spec.live else "boot",
            }
        )

    @app.post(f"{ctx.PREFIX}/api/settings/write", dependencies=[Depends(_auth)])
    async def _settings_write(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        key = str(payload.get("key") or "")
        clear = payload.get("clear") is True
        # 无 .env 只读预检：先于 _stale_revision / 连库护栏 / 签发确认码（2FA
        # 确认前）与模型探测，第一段与第二段都会先命中这里。yaml 写面不受影响。
        if not key.startswith("yaml:"):
            block = ctx.cw.env_write_block_reason()
            if block:
                return _env_readonly_response(block)
        # P5 第一道：发确认码之前就挡掉过期版本——管理员不必白跑一趟私聊
        # 取 2FA 码才发现值已被别人改掉。真正的无竞态校验在写锁内（下面）。
        if ctx._stale_revision(key, str(payload.get("base_rev") or "")):
            raise HTTPException(status_code=409, detail="stale_revision")
        try:
            scope, spec, normalized, file_text = ctx._validate_write(
                key, payload.get("value"), clear=clear
            )
        except ctx.cw.ValueValidationError as e:
            reason = str(e)
            if reason in {"key_not_writable", "yaml_key_not_writable"}:
                raise HTTPException(status_code=403, detail=reason) from e
            if reason.startswith("cluster_disabled:"):
                # 簇开关关闭：与"文件/键冲突"同档 409
                raise HTTPException(status_code=409, detail=reason) from e
            raise HTTPException(status_code=422, detail=reason) from e
        # P3 上下文护栏：CIDR 必须含当前请求 IP、DATABASE_URL 必须连得上；
        # TTS 换端点必须同时提供新 key（H1，REVIEW-858afcc..909e19e）。
        # 放在 _validate_write 之后、两段分叉之前 —— 第一段与第二段各跑一次。
        tts_err = ctx._tts_endpoint_key_guard(key, normalized)
        if tts_err:
            raise HTTPException(status_code=400, detail=tts_err)
        guard_err = await ctx._context_guard(key, file_text, request)
        if guard_err:
            raise HTTPException(status_code=400, detail=guard_err)

        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        secret = bool(getattr(spec, "secret", False))
        source_ip = ctx._login_client_ip(request)
        if not token or not nonce:
            # 第一段：校验通过，发确认码（绑定 nonce+key+新值+5 分钟窗口）
            nonce = secrets.token_hex(8)
            cur_old = ctx._env_value_or_none(key)  # None = 文件缺失，前端显示"未设置"
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, key, file_text),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "key": key,
                    "scope": scope,
                    # 前端在确认框里就要说清"保存后立即生效/需重启"
                    "effective": ("live" if spec.live else "boot"),
                    "secret": bool(getattr(spec, "secret", False)),
                    "clear": clear,
                    # 危险键的影响说明（确认框追加展示；空串 = 无）
                    "warning": ctx._write_warning(key, scope, spec, normalized),
                    "old": (
                        _masked_value(key, cur_old, secret)
                        if cur_old is not None
                        else None
                    ),
                    "new": _masked_value(key, file_text, secret),
                }
            )
        err = ctx._consume_confirm(nonce, token, key, file_text)
        if err:
            raise HTTPException(status_code=400, detail=err)
        if key == "LLM_MODEL":
            # 切模型前先探测：写坏一个模型名会让每轮对话都失败，而 web
            # 路径没有 /model reset 那样的即时自救入口。探测放在消耗确认码
            # **之后**（REVIEW-1b16fa7..9c2d3c1 H3：探测在前时
            # `model@http://attacker` 可让 bot 携主 LLM key POST 任意
            # URL——持 web token 即可触发、无需 2FA 的凭据外带通道；
            # 空 key 的 entry 经 _apply_entry 回落主 key）。探测失败时
            # 退还 nonce，管理员改个名字能直接重试（原"码还有效"的诉求
            # 以退还确认凭证实现）。
            from agentcore.llm.client import parse_model_spec

            # 裸模型名先对回池条目：否则会拿主端点/主 key 去探测
            # 另一家供应商的同名模型（与 /model 的池继承同口径）
            from agentcore.skills.registry import get_shared_llm_client

            from .model_switch import probe_failure_detail

            entry = get_shared_llm_client().resolve_entry(
                parse_model_spec(file_text, allow_key=False)
            )
            detail = await probe_failure_detail(entry)
            if detail:
                ctx._used_confirms.pop(nonce, None)  # 退还本次确认：改名重试
                raise HTTPException(status_code=409, detail=detail)

        async with ctx._write_lock:  # 单进程写者串行化
            # 锁内落盘前复查 env 只读，防并发删文件（TOCTOU）；请求入口的预检
            # 已在 _consume_confirm 前拦截，此处是写锁内的最后防线。
            if scope == "env":
                block = ctx.cw.env_write_block_reason()
                if block:
                    return _env_readonly_response(block)
            # P5 乐观锁：**落盘前**再比对一次版本。放在锁内是因为两个管理员
            # 的二次确认可能相隔很久（2FA 取码要私聊往返），值在这期间被
            # 另一个人改掉时，先前的确认依旧有效——只有这里的比对能挡住
            # 「后写静默覆盖前写」。
            if ctx._stale_revision(key, str(payload.get("base_rev") or "")):
                raise HTTPException(status_code=409, detail="stale_revision")
            try:
                # 备份/补丁/原子写/写后验证/失败还原集中在一处：
                # .env 与 config.yaml 走同一组不变量
                if scope == "yaml":
                    from . import config_yaml as cy

                    result = cy.write_yaml_key(spec, normalized, file_text)
                else:
                    result = ctx.cw.write_env_key(spec, file_text)
            except ctx.cw.ValueValidationError as e:
                # symlink fail-closed / 同键重复出现（合法请求撞脏文件）
                raise HTTPException(status_code=409, detail=str(e)) from e
            except ValueError as e:
                # config_yaml 的定位错误（key_not_found/重复行）
                raise HTTPException(status_code=409, detail=str(e)) from e
            except ctx.cw.EnvWriteError as e:
                # env_file_missing 竞态兜底按只读 409 返回而非误导性 500
                if str(e) == ENV_FILE_MISSING_REASON:
                    return _env_readonly_response(str(e))
                raise HTTPException(status_code=500, detail=str(e)) from e
            except OSError as e:
                raise ctx._write_os_error(e) from e
        old_value = result.old
        backup = result.backup
        if scope == "yaml":
            from . import config_yaml as cy

            effective = cy.apply_runtime(spec, normalized)
        else:
            effective = ctx.cw.apply_runtime(spec, normalized, file_text)
        from agentcore.diagnostics import record as _record

        if secret:
            # P3：凭据类只记 key / 动作，不记值（连掩码也不记——审计面板会被
            # 截图外传，"***" 之外的任何片段都是泄漏面）
            _record(
                "config_write",
                key=key,
                secret=True,
                action="clear" if clear else "set",
                backup=backup.name,
                effective=effective,
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
        else:
            _record(
                "config_write",
                key=key,
                old=_masked_value(key, old_value, secret),
                new=_masked_value(key, file_text, secret),
                backup=backup.name,
                effective=effective,
                # 定稿「审计 who/when/key/old→new」的 who：CIDR 是门禁不是
                # 记录，同一 token 多人共持时靠它区分操作者（REVIEW M10）；
                # M08：反代下取真实客户端 IP，而不是反代 peer。
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
        return JSONResponse(
            {
                "ok": True,
                "key": key,
                "scope": scope,
                "old": _masked_value(key, old_value, secret),
                "new": _masked_value(key, file_text, secret),
                "effective": effective,
                "backup": backup.name,
                # P5：把新版本号回给前端，省一次全量刷新
                "rev": ctx._settings_rev(key),
            }
        )
