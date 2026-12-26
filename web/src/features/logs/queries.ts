import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, type Query } from "@tanstack/react-query";
import { visiblePolling } from "../../lib/polling";
import { getLogFiles, getLogWindow } from "./api";
import {
  AUTO_REFRESH_MS,
  MAX_LOG_LINES,
  type LogFeedLine,
  type LogFeedMeta,
  type LogFilesResponse,
  type LogLine,
} from "./types";

const logFilesKey = ["logs", "files"] as const;

const logFilesPolling = visiblePolling(30_000) as (
  query: Query<LogFilesResponse, Error, LogFilesResponse, readonly unknown[]>,
) => number | false;

export function useLogFilesQuery() {
  return useQuery({
    queryKey: logFilesKey,
    queryFn: ({ signal }) => getLogFiles(signal),
    refetchInterval: logFilesPolling,
    refetchIntervalInBackground: false,
  });
}

export interface LogFeedFilters {
  file: string;
  level?: string;
  module?: string;
  grep?: string;
  bytes: number;
}

export interface UseLogFeedOptions extends LogFeedFilters {
  autoRefresh: boolean;
}

export interface LogFeedState {
  lines: LogFeedLine[];
  meta: LogFeedMeta | null;
  errors: string[];
  error: Error | null;
  hasLoaded: boolean;
  isInitialLoading: boolean;
  isFetching: boolean;
  isVisible: boolean;
  refresh: () => void;
}

interface FeedSnapshot {
  key: string;
  lines: LogFeedLine[];
  meta: LogFeedMeta | null;
  errors: string[];
  error: Error | null;
  hasLoaded: boolean;
  isFetching: boolean;
}

function createInitialSnapshot(key: string): FeedSnapshot {
  return {
    key,
    lines: [],
    meta: null,
    errors: [],
    error: null,
    hasLoaded: false,
    isFetching: true,
  };
}

function readVisibility(): boolean {
  if (typeof document === "undefined") return true;
  return document.visibilityState !== "hidden";
}

function isAbortError(value: unknown): boolean {
  return (
    (value instanceof DOMException && value.name === "AbortError") ||
    (value instanceof Error && value.name === "AbortError")
  );
}

function withStableLineIds(
  lines: LogLine[],
  file: string,
  startOffset: number,
): LogFeedLine[] {
  return lines.map((line, index) => ({
    ...line,
    id: `${file}:${startOffset}:${index}`,
  }));
}

export function useLogFeed(options: UseLogFeedOptions): LogFeedState {
  const { file, level, module, grep, bytes, autoRefresh } = options;

  const [snapshot, setSnapshot] = useState<FeedSnapshot>(() =>
    createInitialSnapshot(""),
  );
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [isVisible, setIsVisible] = useState(readVisibility);

  const requestKey = [
    file,
    level ?? "",
    module ?? "",
    grep ?? "",
    String(bytes),
    String(refreshVersion),
  ].join("\u0000");
  const current =
    snapshot.key === requestKey ? snapshot : createInitialSnapshot(requestKey);

  const cursorRef = useRef(0);
  const generationRef = useRef<string | undefined>(undefined);
  const inFlightRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    const handleVisibility = () => {
      setIsVisible(readVisibility());
    };
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, []);

  const loadWindow = useCallback(
    async (key: string, after: number, mode: "replace" | "append") => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;
      const controller = new AbortController();
      abortRef.current = controller;
      const seq = ++seqRef.current;

      try {
        const response = await getLogWindow(
          {
            file,
            level,
            module,
            grep,
            bytes,
            after,
            generation: mode === "append" ? generationRef.current : undefined,
          },
          controller.signal,
        );
        if (seq !== seqRef.current) return;

        const endOffset = response.end_offset;
        const hasEndOffset =
          typeof endOffset === "number" && Number.isFinite(endOffset);
        if (hasEndOffset) {
          cursorRef.current = endOffset;
        }
        const nextGeneration =
          response.generation ?? response.file_identity ?? response.identity;
        if (nextGeneration !== undefined) {
          generationRef.current = nextGeneration;
        } else if (mode === "replace" || response.reset) {
          generationRef.current = undefined;
        }
        const incoming = withStableLineIds(
          Array.isArray(response.lines) ? response.lines : [],
          response.file || file,
          mode === "append" && !response.reset ? after : response.start_offset ?? after,
        );
        const responseErrors = Array.isArray(response.errors) ? response.errors : [];

        setSnapshot((previous) => {
          const base =
            previous.key === key ? previous : createInitialSnapshot(key);
          const incremental = mode === "append" && after > 0 && !response.reset;
          const nextLines = incremental
            ? [...base.lines, ...incoming].slice(-MAX_LOG_LINES)
            : incoming.slice(-MAX_LOG_LINES);
          return {
            key,
            lines: nextLines,
            meta: {
              file: response.file || file,
              generatedAt: response.generated_at,
              size: response.size,
              startOffset: response.start_offset,
              endOffset: response.end_offset,
              returned: response.returned,
              reset: response.reset,
              truncated: response.truncated,
              generation: nextGeneration,
            },
            errors: hasEndOffset
              ? responseErrors
              : responseErrors.length > 0
                ? responseErrors
                : base.errors,
            error: null,
            hasLoaded: true,
            isFetching: false,
          };
        });
      } catch (caught) {
        if (seq !== seqRef.current) return;
        if (isAbortError(caught)) return;
        const nextError =
          caught instanceof Error ? caught : new Error("日志读取失败");
        setSnapshot((previous) => {
          const base =
            previous.key === key ? previous : createInitialSnapshot(key);
          return {
            ...base,
            key,
            error: nextError,
            isFetching: false,
          };
        });
      } finally {
        if (seq === seqRef.current) {
          inFlightRef.current = false;
          abortRef.current = null;
        }
      }
    },
    [file, level, module, grep, bytes],
  );

  useEffect(() => {
    const seq = ++seqRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    inFlightRef.current = false;
    cursorRef.current = 0;
    generationRef.current = undefined;
    void Promise.resolve().then(() => {
      if (seq !== seqRef.current) return;
      return loadWindow(requestKey, 0, "replace");
    });

    return () => {
      seqRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = null;
      inFlightRef.current = false;
    };
  }, [loadWindow, requestKey]);

  useEffect(() => {
    if (!autoRefresh || !isVisible) return;
    const timer = window.setInterval(() => {
      if (inFlightRef.current) return;
      const cursor = cursorRef.current;
      setSnapshot((previous) =>
        previous.key === requestKey
          ? { ...previous, isFetching: true }
          : previous,
      );
      void loadWindow(requestKey, cursor, cursor > 0 ? "append" : "replace");
    }, AUTO_REFRESH_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [autoRefresh, isVisible, loadWindow, requestKey]);

  const refresh = useCallback(() => {
    setRefreshVersion((value) => value + 1);
  }, []);

  return {
    lines: current.lines,
    meta: current.meta,
    errors: current.errors,
    error: current.error,
    hasLoaded: current.hasLoaded,
    isInitialLoading: !current.hasLoaded && !current.error,
    isFetching: current.isFetching,
    isVisible,
    refresh,
  };
}
