export const LOG_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] as const;

export type LogLevel = (typeof LOG_LEVELS)[number];

export const LOG_FILE_PATTERN = /^agent\.log(\.\d{4}-\d{2}-\d{2})?$/;

export const LOG_BYTE_WINDOWS = [65536, 131072, 262144] as const;
export type LogByteWindow = (typeof LOG_BYTE_WINDOWS)[number];
export const DEFAULT_LOG_BYTES: LogByteWindow = 65536;
export const MAX_GREP_LENGTH = 100;
export const MAX_MODULE_LENGTH = 80;
export const MAX_LOG_LINES = 3000;
export const AUTO_REFRESH_MS = 3000;
export const LOG_DOWNLOAD_WARN_BYTES = 10 * 1024 * 1024;
export const MAX_LOG_DOWNLOAD_BYTES = 200 * 1024 * 1024;

export interface LogFileInfo {
  name: string;
  size: number;
  mtime: number;
  current: boolean;
}

export interface LogFilesResponse {
  generated_at?: number | string;
  files: LogFileInfo[];
  errors: string[];
}

export interface LogLine {
  ts: string;
  level: string;
  logger: string;
  msg: string;
}

export interface LogFeedLine extends LogLine {
  id: string;
}

export interface LogWindowResponse {
  file: string;
  lines: LogLine[];
  errors: string[];
  generated_at?: number | string;
  size?: number;
  start_offset?: number;
  end_offset?: number;
  returned?: number;
  reset?: boolean;
  truncated?: boolean;
  generation?: string;
  file_identity?: string;
  identity?: string;
}

export interface LogQueryParams {
  file: string;
  bytes: number;
  after: number;
  level?: string;
  module?: string;
  grep?: string;
  generation?: string;
}

export interface LogFeedMeta {
  file: string;
  generatedAt?: number | string;
  size?: number;
  startOffset?: number;
  endOffset?: number;
  returned?: number;
  reset?: boolean;
  truncated?: boolean;
  generation?: string;
}
