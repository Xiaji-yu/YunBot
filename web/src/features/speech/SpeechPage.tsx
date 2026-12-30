import { useMemo, useState } from "react";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { ConfigLinks } from "../../components/ConfigLinks";
import { PageHeader } from "../../components/PageHeader";
import { Spinner } from "../../components/Spinner";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import { apiErrorMessage, envWriteReadonlyMessage } from "../../lib/api/settings";
import type { Effective, SettingItem } from "../../lib/api/types";
import { SettingEditor } from "../settings/SettingEditor";
import { normalizeBool } from "../settings/boolean";
import { useSettingsQuery } from "../settings/queries";
import styles from "./SpeechPage.module.css";

const TTS_POLL_MS = 15_000;

interface TtsStatus {
  effective: Effective;
  enabled: boolean;
  voice_probability: number;
  provider_ready: boolean;
  silk_ready: boolean;
  silk_reason: string;
  model: string;
  voice: string;
  allowed_group_count: number;
  max_chars: number;
}

function displayValue(item: SettingItem): string {
  if (item.secret) return item.is_set ? "已设置（值不回显）" : "未设置";
  if (item.kind === "bool") {
    const parsed = normalizeBool(item.value ?? item.default);
    if (parsed !== null) return parsed ? "开启" : "关闭";
  }
  const value = item.value ?? item.default;
  if (value === null || value === undefined || value === "") return "未设置";
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "未设置";
  const text = String(value);
  return text.length > 80 ? `${text.slice(0, 80)}…` : text;
}

function asTtsStatus(value: unknown): TtsStatus | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Partial<TtsStatus>;
  if (
    typeof candidate.enabled !== "boolean" ||
    typeof candidate.provider_ready !== "boolean" ||
    typeof candidate.silk_ready !== "boolean"
  ) {
    return null;
  }
  return {
    effective: candidate.effective === "live" ? "live" : "boot",
    enabled: candidate.enabled,
    voice_probability: typeof candidate.voice_probability === "number" ? candidate.voice_probability : 0,
    provider_ready: candidate.provider_ready,
    silk_ready: candidate.silk_ready,
    silk_reason: typeof candidate.silk_reason === "string" ? candidate.silk_reason : "",
    model: typeof candidate.model === "string" ? candidate.model : "",
    voice: typeof candidate.voice === "string" ? candidate.voice : "",
    allowed_group_count: typeof candidate.allowed_group_count === "number" ? candidate.allowed_group_count : 0,
    max_chars: typeof candidate.max_chars === "number" ? candidate.max_chars : 0,
  };
}

export function SpeechPage() {
  const settings = useSettingsQuery(TTS_POLL_MS);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  const cluster = useMemo(
    () => settings.data?.clusters?.find((entry) => entry.id === "tts") ?? null,
    [settings.data?.clusters],
  );
  const selectedItem = useMemo(
    () => cluster?.items.find((item) => item.key === selectedKey) ?? null,
    [cluster?.items, selectedKey],
  );
  const tts = asTtsStatus(settings.data?.tts);

  if (settings.isPending && !settings.data) return <LoadingPanel label="正在读取语音配置…" />;
  if (settings.isError && !settings.data) {
    return (
      <ErrorPanel
        title="语音配置读取失败"
        message={apiErrorMessage(settings.error)}
        onRetry={() => void settings.refetch()}
      />
    );
  }
  if (!settings.data) return null;

  const data = settings.data;
  const ready = Boolean(tts?.provider_ready && tts.silk_ready);
  const stateLabel = !tts ? "UNAVAILABLE" : ready ? "READY" : "DEGRADED";
  const gateValue = normalizeBool(cluster?.gate_value);
  const gateDisabled = Boolean(cluster?.gate_key && (gateValue === false || cluster.enabled === false));
  const lockedReason = "TTS 功能簇当前已关闭，请先启用 TTS 开关。";
  function isLockedItem(item: SettingItem) {
    return gateDisabled && Boolean(cluster?.gate_key) && item.key !== cluster?.gate_key;
  }

  return (
    <div className={styles.page}>
      <PageHeader
        code="03"
        title="语音"
        description="查看 TTS 运行状态，并通过同源设置写面维护模型、音色、概率与限额。"
        actions={
          <Button
            type="button"
            variant="secondary"
            onClick={() => void settings.refetch()}
            disabled={settings.isFetching}
          >
            {settings.isFetching ? <Spinner label="正在刷新" /> : null}
            刷新语音状态
          </Button>
        }
      />

      <ConfigLinks links={[{ to: "/settings?cluster=tts", label: "语音合成配置" }]} />

      {settings.isError ? (
        <Alert tone="warning" title="自动刷新失败">
          自动刷新失败，当前显示上次成功读取的数据。
        </Alert>
      ) : null}
      {!data.write_enabled ? (
        <Alert tone="warning" title="写面当前关闭">
          语音配置可以查看，但修改需要启用 web 写面。页面不会绕过确认或版本校验。
        </Alert>
      ) : null}
      {data.write_enabled && !data.env_write.writable ? (
        <Alert tone="warning" title="环境设置只读">
          {envWriteReadonlyMessage(data.env_write.reason)}
        </Alert>
      ) : null}
      {data.errors.length ? (
        <Alert tone="warning" title="部分语音数据不可用">
          {data.errors.join("；")}
        </Alert>
      ) : null}

      <section className={styles.statusSection} aria-labelledby="tts-status-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">TTS / RUNTIME</span>
            <h2 id="tts-status-title">运行状态</h2>
          </div>
          <span className={`${styles.stateBadge} ${ready ? styles.stateReady : styles.stateWarn}`}>
            {stateLabel}
          </span>
        </div>
        {tts ? (
          <dl className={styles.statusGrid} aria-label="TTS 运行状态">
            <div><dt>配置开关</dt><dd>{tts.enabled ? "开启" : "关闭"}</dd></div>
            <div><dt>语音回复概率</dt><dd>{tts.voice_probability}%</dd></div>
            <div><dt>Provider</dt><dd>{tts.provider_ready ? "就绪" : "未就绪"}</dd></div>
            <div>
              <dt>SILK 编码</dt>
              <dd>{tts.silk_ready ? "就绪" : tts.silk_reason || "不可用"}</dd>
            </div>
            <div><dt>模型</dt><dd><code>{tts.model || "未设置"}</code></dd></div>
            <div><dt>音色</dt><dd><code>{tts.voice || "未设置"}</code></dd></div>
            <div><dt>群白名单</dt><dd>{tts.allowed_group_count} 个群</dd></div>
            <div><dt>单次上限</dt><dd>{tts.max_chars} 字</dd></div>
            <div><dt>状态口径</dt><dd>{tts.effective === "boot" ? "重启后生效" : "即时生效"}</dd></div>
          </dl>
        ) : (
          <EmptyPanel title="TTS 状态不可用" message="设置响应未包含可用的语音状态，请稍后刷新。" />
        )}
      </section>

      <section className={styles.section} aria-labelledby="tts-config-title">
        <div className={styles.sectionHeading}>
          <div>
            <span className="mono">TTS / CONFIG</span>
            <h2 id="tts-config-title">语音配置</h2>
            <p>敏感值只写不回显；启用开关保存后仍需重启，不能把保存成功当作已经生效。</p>
          </div>
          {cluster ? <span className={styles.count}>{cluster.items.length} 项</span> : null}
        </div>

        {gateDisabled ? (
          <Alert tone="warning" title="TTS 功能簇当前已关闭">
            请先启用 TTS 开关（AGENT_TTS_ENABLED）并保存，再修改同簇其他配置项。
          </Alert>
        ) : null}

        {cluster ? (
          cluster.items.length ? (
            <div className={styles.items}>
              {cluster.items.map((item) => {
                const locked = isLockedItem(item);
                return (
                  <button
                    key={item.key}
                    type="button"
                    className={styles.item}
                    onClick={() => setSelectedKey(item.key)}
                  >
                    <span className={styles.itemMain}>
                      <strong>{item.label}</strong>
                      <code>{item.key}</code>
                      <small>{item.description}</small>
                    </span>
                    <span className={styles.itemValue}>{displayValue(item)}</span>
                    <span className={styles.itemMeta}>
                      <span>{item.live ? "即时生效" : "重启生效"}</span>
                      <span>
                        {locked
                          ? "需先启用 TTS 开关"
                          : data.write_enabled && item.writable
                            ? "可写"
                            : "只读"}
                      </span>
                      {item.secret ? <span>secret</span> : null}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <EmptyPanel title="暂无语音配置项" message="设置 schema 未返回 TTS 配置项。" />
          )
        ) : (
          <EmptyPanel title="语音配置不可用" message="设置响应未包含 TTS 功能簇。" />
        )}
      </section>

      <section className={styles.notes} aria-label="生效与投递边界">
        <article>
          <span className="mono">EFFECTIVE</span>
          <h3>生效与写入</h3>
          <ul>
            <li>启用开关修改后需要重启；模型、音色与限额在技能已注册时可实时生效。</li>
            <li>写入保留两段确认、单次 nonce、版本校验、审计与改前备份。</li>
            <li>端点与 key 可写但只写不回显；已有端点或 key 时更换端点需经 SSH 成对修改，避免旧 key 发往新端点。</li>
            <li>功能簇关闭时，除 TTS 开关外的同簇配置项会被锁定，需先启用开关。</li>
          </ul>
        </article>
        <article>
          <span className="mono">DELIVERY</span>
          <h3>投递边界</h3>
          <ul>
            <li>私聊仅 SUPERUSERS；群聊使用独立白名单，空白名单等于全部拒绝。</li>
            <li>cron / unattended 执行层拒绝语音投递。</li>
            <li>发送结果不确定时本轮熔断，绝不自动补发。</li>
          </ul>
        </article>
      </section>

      {selectedItem ? (
        <SettingEditor
          key={selectedItem.key}
          item={selectedItem}
          writeEnabled={data.write_enabled}
          lockedReason={isLockedItem(selectedItem) ? lockedReason : undefined}
          onClose={() => setSelectedKey(null)}
          onSaved={() => setSelectedKey(null)}
        />
      ) : null}
    </div>
  );
}
