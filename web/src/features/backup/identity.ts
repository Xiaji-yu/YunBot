import type { BackupItem } from "./types";

export type BackupItemIdentitySource = Pick<BackupItem, "name" | "bytes" | "mtime" | "sha256" | "hash">;

export function backupItemIdentity(item: BackupItemIdentitySource): string {
  return JSON.stringify([
    item.name,
    item.bytes,
    item.mtime,
    item.sha256 ?? null,
    item.hash ?? null,
  ]);
}
