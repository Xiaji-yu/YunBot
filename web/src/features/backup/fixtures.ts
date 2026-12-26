import type {
  BackupDeleteConfirmation,
  BackupDownloadConfirmation,
  BackupItem,
  BackupResponse,
  BackupRunConfirmation,
  BackupVerifyResult,
} from "./types";

export function createBackupItem(overrides: Partial<BackupItem> = {}): BackupItem {
  return {
    name: "yunbot-2026-12-26.sql.gz",
    bytes: 1_048_576,
    mtime: 1_767_225_600,
    kind: "pg_dump",
    age_h: 2,
    has_sha256: true,
    ...overrides,
  };
}

export function createBackupFixture(overrides: Partial<BackupResponse> = {}): BackupResponse {
  const latest = createBackupItem();
  const older = createBackupItem({
    name: "yunbot-2026-12-24.sql.gz",
    bytes: 524_288,
    mtime: 1_767_139_200,
    age_h: 50,
  });

  return {
    generated_at: 1_767_312_000,
    write_enabled: true,
    errors: [],
    job: {
      running: false,
      started_at: null,
      last: {
        name: latest.name,
        strategy: "manual",
        bytes: latest.bytes,
        pruned: 0,
        mirrored: false,
      },
      last_error: null,
    },
    enabled: true,
    dir: "/srv/yunbot-backups",
    keep: 10,
    mirror_dir: "",
    items: [latest, older],
    latest,
    totals: { count: 2, bytes: latest.bytes + older.bytes },
    disk: { total: 10_737_418_240, used: 4_294_967_296, free: 6_442_450_944 },
    mirror: { configured: false, dir: "", readable: true },
    ...overrides,
  };
}

export function createEmptyBackupFixture(): BackupResponse {
  return createBackupFixture({
    items: [],
    latest: null,
    totals: { count: 0, bytes: 0 },
    job: { running: false, started_at: null, last: null, last_error: null },
  });
}

export function createBackupRunConfirmation(): BackupRunConfirmation {
  return {
    need_confirm: true,
    confirm_token: "test-run-confirm-token",
    confirm_nonce: "test-run-confirm-nonce",
    expires_in: 300,
    dir: "/srv/yunbot-backups",
    keep: 10,
    mirror_dir: "",
  };
}

export function createBackupDeleteConfirmation(
  item: BackupItem = createBackupItem(),
): BackupDeleteConfirmation {
  return {
    need_confirm: true,
    confirm_token: "test-delete-confirm-token",
    confirm_nonce: "test-delete-confirm-nonce",
    expires_in: 300,
    name: item.name,
    bytes: item.bytes,
    mtime: item.mtime,
  };
}

export function createBackupDownloadConfirmation(
  item: BackupItem = createBackupItem(),
): BackupDownloadConfirmation {
  return {
    need_confirm: true,
    confirm_token: "test-download-confirm-token",
    confirm_nonce: "test-download-confirm-nonce",
    expires_in: 300,
    name: item.name,
    bytes: item.bytes,
    mtime: item.mtime,
  };
}

export function createBackupVerifyResult(
  overrides: Partial<BackupVerifyResult> = {},
): BackupVerifyResult {
  return {
    name: "yunbot-2026-12-26.sql.gz",
    ok: true,
    kind: "pg_dump",
    status: "ok",
    checksum: "verified",
    ...overrides,
  };
}
