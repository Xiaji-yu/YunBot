import type { Query } from "@tanstack/react-query";
import { afterEach, describe, expect, it } from "vitest";
import { createBackupFixture } from "./fixtures";
import { backupPolling } from "./queries";
import type { BackupResponse } from "./types";

type BackupQuery = Query<BackupResponse, Error, BackupResponse, readonly unknown[]>;

function queryWith(data: BackupResponse | undefined) {
  return { state: { data } } as BackupQuery;
}

function setVisibility(value: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value,
  });
}

afterEach(() => {
  setVisibility("visible");
});

describe("backup polling", () => {
  it("waits for the first snapshot before scheduling polls", () => {
    setVisibility("visible");
    expect(backupPolling(queryWith(undefined))).toBe(false);
  });

  it("stops while the document is hidden", () => {
    setVisibility("hidden");
    expect(backupPolling(queryWith(createBackupFixture()))).toBe(false);
  });

  it("polls every five seconds while a backup job is running", () => {
    setVisibility("visible");
    const data = createBackupFixture();
    data.job.running = true;
    expect(backupPolling(queryWith(data))).toBe(5_000);
  });

  it("polls every thirty seconds while idle", () => {
    setVisibility("visible");
    expect(backupPolling(queryWith(createBackupFixture()))).toBe(30_000);
  });
});
