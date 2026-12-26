export type BackupKind = "jsonl" | "pg_dump" | "pg_dump_encrypted";
export type BackupVerifyStatus = "ok" | "corrupt" | "unreadable";
export type BackupChecksumStatus = "verified" | "missing" | "mismatch" | "unreadable";

export interface BackupItem {
  name: string;
  bytes: number;
  mtime: number;
  kind: BackupKind;
  age_h: number;
  has_sha256: boolean;
  sha256?: string | null;
  hash?: string | null;
}

export interface BackupJobLast {
  name: string;
  strategy: string | null;
  bytes: number | null;
  pruned: unknown;
  mirrored: boolean | null;
}

export interface BackupResponse {
  generated_at: number;
  write_enabled: boolean;
  errors: string[];
  job: {
    running: boolean;
    started_at: number | null;
    last: BackupJobLast | null;
    last_error: string | null;
  };
  enabled: boolean;
  dir: string;
  keep: number;
  mirror_dir: string;
  items: BackupItem[] | null;
  latest: BackupItem | null;
  totals: { count: number; bytes: number } | null;
  disk: { total: number; used: number; free: number } | null;
  mirror: { configured: boolean; dir: string; readable: boolean };
}

export interface BackupConfirmFields {
  confirm_token: string;
  confirm_nonce: string;
}

export interface BackupRunConfirmation extends BackupConfirmFields {
  need_confirm: true;
  expires_in: number;
  dir: string;
  keep: number;
  mirror_dir: string;
}

export interface BackupDeleteConfirmation extends BackupConfirmFields {
  need_confirm: true;
  expires_in: number;
  name: string;
  bytes: number;
  mtime: number;
}

export interface BackupDownloadConfirmation extends BackupConfirmFields {
  need_confirm: true;
  expires_in: number;
  name: string;
  bytes: number;
  mtime: number;
}

export interface BackupRunResult {
  ok: true;
  job: "running";
}

export interface BackupDeleteResult {
  ok: true;
  name: string;
}

export interface BackupDownloadTicket {
  ok: true;
  name: string;
  bytes: number;
  download_url: string;
  expires_in: number;
}

export interface BackupVerifyResult {
  name: string;
  ok: boolean;
  kind?: BackupKind;
  status?: BackupVerifyStatus;
  checksum: BackupChecksumStatus;
  error?: string;
  tables?: Record<string, number>;
}
