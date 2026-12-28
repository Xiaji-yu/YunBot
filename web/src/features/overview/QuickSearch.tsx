import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useSettingsQuery } from "../settings/queries";
import { NAV_GROUPS, navPagePath, settingClusterPath } from "../../app/navigation";
import { scoreSearchTerms, useComposedInput } from "../../lib/useComposedInput";
import styles from "./QuickSearch.module.css";

interface QuickResult {
  id: string;
  kind: "setting" | "page";
  title: string;
  meta: string;
  to: string;
  score: number;
  order: number;
}

const MAX_RESULTS = 8;

function buildSettingsPath(clusterId: string, key: string) {
  const params = new URLSearchParams();
  if (clusterId !== "advanced") params.set("cluster", clusterId);
  params.set("q", key);
  params.set("key", key);
  const pathname = clusterId === "advanced" ? "/settings/advanced" : "/settings";
  return `${pathname}?${params.toString()}`;
}

export function QuickSearch() {
  const navigate = useNavigate();
  const settings = useSettingsQuery();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const input = useComposedInput(query, (value) => {
    setQuery(value);
    setOpen(true);
  });

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  const trimmed = query.trim();
  const results = useMemo<QuickResult[]>(() => {
    if (!trimmed) return [];
    const next: QuickResult[] = [];
    let order = 0;
    for (const entry of settings.data?.clusters ?? []) {
      for (const item of entry.items) {
        const score = scoreSearchTerms(
          [
            item.key,
            item.label,
            item.description,
            item.group,
            entry.title,
            entry.description,
          ].join(" "),
          trimmed,
        );
        if (score === null) continue;
        next.push({
          id: `setting:${entry.id}:${item.key}`,
          kind: "setting",
          title: item.label,
          meta: `${settingClusterPath(entry.id, entry.title)} · ${item.key}`,
          to: buildSettingsPath(entry.id, item.key),
          score,
          order: order++,
        });
      }
    }
    for (const group of NAV_GROUPS) {
      for (const item of group.items) {
        const score = scoreSearchTerms(
          [item.label, item.description, item.code, group.label].join(" "),
          trimmed,
        );
        if (score === null) continue;
        next.push({
          id: `page:${item.to}`,
          kind: "page",
          title: item.label,
          meta: navPagePath(group.label, item.label),
          to: item.to,
          score,
          order: order++,
        });
      }
    }
    return next
      .sort((a, b) => b.score - a.score || a.order - b.order)
      .slice(0, MAX_RESULTS);
  }, [settings.data?.clusters, trimmed]);

  function go(result: QuickResult) {
    setQuery("");
    setOpen(false);
    navigate(result.to);
  }

  const showPanel = open && trimmed.length > 0;

  return (
    <div className={styles.quickSearch} ref={containerRef}>
      <label className={styles.field}>
        <span className={styles.label}>快捷搜索</span>
        <input
          type="search"
          aria-label="快捷搜索"
          placeholder="搜索配置或页面…"
          autoComplete="off"
          onFocus={() => setOpen(true)}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              setOpen(false);
              event.currentTarget.blur();
            } else if (event.key === "Enter" && results.length > 0) {
              event.preventDefault();
              go(results[0]);
            }
          }}
          {...input}
        />
      </label>
      {showPanel ? (
        <div className={styles.panel} role="region" aria-label="快捷搜索结果">
          {results.length === 0 ? (
            <p className={styles.empty}>
              {settings.isPending && !settings.data ? "正在读取配置…" : "没有匹配的配置或页面。"}
            </p>
          ) : (
            <ul className={styles.list}>
              {results.map((result) => (
                <li key={result.id}>
                  <button
                    type="button"
                    className={styles.result}
                    onClick={() => go(result)}
                  >
                    <span className={styles.resultTitle}>{result.title}</span>
                    <span className={styles.resultMeta}>{result.meta}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
    </div>
  );
}
