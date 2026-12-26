import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { PageHeader } from "../../components/PageHeader";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "../../components/StateViews";
import type { SettingItem } from "../../lib/api/types";
import { SettingEditor } from "./SettingEditor";
import { useSettingsQuery } from "./queries";
import styles from "./SettingsPage.module.css";

function displayValue(item: SettingItem): string {
  if (item.secret) return item.is_set ? "已设置" : "未设置";
  const value = item.value ?? item.default;
  if (value === null || value === undefined || value === "") return "未设置";
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  if (Array.isArray(value)) return value.join(", ");
  const text = String(value);
  return text.length > 100 ? `${text.slice(0, 100)}…` : text;
}

function matches(item: SettingItem, clusterTitle: string, query: string) {
  if (!query) return true;
  return [
    item.key,
    item.label,
    item.description,
    item.group,
    clusterTitle,
    displayValue(item),
    item.live ? "live 即时生效" : "boot 重启生效",
  ]
    .join(" ")
    .toLowerCase()
    .includes(query);
}

export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const cluster = params.get("cluster") ?? "";
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const settings = useSettingsQuery();

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (selectedKey) return;
      const target = event.target as HTMLElement | null;
      const editing = target?.matches("input, textarea, select, [contenteditable='true']");
      if ((event.key === "/" && !editing) || ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k")) {
        event.preventDefault();
        searchRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [selectedKey]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (settings.data?.clusters ?? [])
      .filter((entry) => !cluster || entry.id === cluster)
      .map((entry) => ({
        ...entry,
        items: entry.items.filter((item) => matches(item, entry.title, needle)),
      }))
      .filter((entry) => !needle || entry.items.length > 0);
  }, [settings.data?.clusters, cluster, query]);

  const selectedItem = useMemo(() => {
    if (!selectedKey || !settings.data) return null;
    for (const entry of settings.data.clusters ?? []) {
      const item = entry.items.find((candidate) => candidate.key === selectedKey);
      if (item) return item;
    }
    return null;
  }, [selectedKey, settings.data]);

  function updateParam(key: "q" | "cluster", value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }

  if (settings.isPending) return <LoadingPanel label="正在读取配置…" />;
  if (settings.isError) {
    return <ErrorPanel title="配置读取失败" message={settings.error.message} onRetry={() => void settings.refetch()} />;
  }
  if (!settings.data) return null;

  const clusters = settings.data.clusters ?? [];
  const total = clusters.reduce((sum, entry) => sum + entry.total, 0);
  const writable = clusters.reduce((sum, entry) => sum + entry.writable, 0);
  const secretCount = settings.data.settings.secret_count ?? 0;
  const envWritable = settings.data.env_write.writable;

  return (
    <div className={styles.page}>
      <PageHeader
        title="设置详情"
        description="跨功能簇检索、预览并逐项修改配置。敏感值只写不回显。"
        code="/settings"
        actions={<Button type="button" variant="secondary" onClick={() => void settings.refetch()}>刷新配置</Button>}
      />

      <div className={styles.summary} aria-label="设置摘要">
        <div><span>配置项</span><strong>{total}</strong></div>
        <div><span>可写</span><strong>{writable}</strong></div>
        <div><span>敏感项</span><strong>{secretCount}</strong></div>
        <div><span>环境写面</span><strong>{envWritable ? "可写" : "只读"}</strong></div>
      </div>

      {!settings.data.write_enabled || !envWritable ? (
        <Alert tone="warning" title="写入能力受限">
          {!settings.data.write_enabled
            ? "当前部署未开启配置写面，只能查看。"
            : settings.data.env_write.reason || ".env 当前只读；config.yaml 与 Provider 写面不受影响。"}
        </Alert>
      ) : null}
      {settings.data.errors.length ? (
        <Alert tone="warning" title="部分数据不可用">{settings.data.errors.join("；")}</Alert>
      ) : null}

      <div className={styles.toolbar}>
        <label className={styles.search}>
          <span>搜索配置</span>
          <input
            ref={searchRef}
            type="search"
            value={query}
            onChange={(event) => updateParam("q", event.target.value)}
            placeholder="键名、说明或功能簇；按 / 聚焦"
            autoComplete="off"
          />
        </label>
        <span className={styles.resultCount}>{filtered.reduce((sum, entry) => sum + entry.items.length, 0)} 项匹配</span>
      </div>

      <div className={styles.content}>
        {filtered.length === 0 ? (
          <EmptyPanel title="没有匹配的配置" message="试试键名、说明或功能簇名称。" />
        ) : filtered.map((entry) => (
          <section key={entry.id} className={styles.cluster} aria-labelledby={`cluster-${entry.id}`}>
            <header className={styles.clusterHeader}>
              <div>
                <span className="mono">{entry.enabled ? "ENABLED" : "DISABLED"}</span>
                <h2 id={`cluster-${entry.id}`}>{entry.title}</h2>
                <p>{entry.description}</p>
              </div>
              <div className={styles.clusterStats}>
                <span>{entry.items.length} 项</span>
                <span>{entry.writable} 可写</span>
                {entry.danger ? <span>{entry.danger} 高风险</span> : null}
              </div>
            </header>
            <div className={styles.items}>
              {entry.items.map((item) => (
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
                    <span>{item.live ? "即时" : "重启"}</span>
                    <span>{settings.data.write_enabled && item.writable ? "可写" : "只读"}</span>
                    {item.secret ? <span>secret</span> : null}
                  </span>
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>

      {selectedItem ? (
        <SettingEditor
          key={selectedItem.key}
          item={selectedItem}
          writeEnabled={settings.data.write_enabled}
          onClose={() => setSelectedKey(null)}
          onSaved={() => setSelectedKey(null)}
        />
      ) : null}
    </div>
  );
}
