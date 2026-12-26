import { useMutation, useQuery, type Query } from "@tanstack/react-query";
import {
  backupQueryKey,
  getBackup,
  requestBackupDelete,
  requestBackupDownload,
  requestBackupRun,
  verifyBackup,
} from "./api";
import type {
  BackupDeleteConfirmation,
  BackupDownloadConfirmation,
  BackupResponse,
  BackupRunConfirmation,
} from "./types";

type BackupQuery = Query<BackupResponse, Error, BackupResponse, readonly unknown[]>;

export function backupPolling(query: BackupQuery): number | false {
  if (typeof document === "undefined" || document.visibilityState !== "visible") {
    return false;
  }
  const data = query.state.data;
  if (data === undefined) return false;
  return data.job.running ? 5_000 : 30_000;
}

export function useBackupQuery() {
  return useQuery({
    queryKey: backupQueryKey,
    queryFn: ({ signal }) => getBackup(signal),
    refetchInterval: backupPolling,
    refetchIntervalInBackground: false,
  });
}

export function useVerifyBackupMutation() {
  return useMutation({
    retry: false,
    mutationFn: (input: { name: string; signal?: AbortSignal }) =>
      verifyBackup(input.name, input.signal),
  });
}

export function useRunBackupMutation() {
  return useMutation({
    retry: false,
    mutationFn: (input: { confirm?: BackupRunConfirmation; signal?: AbortSignal }) =>
      requestBackupRun(
        input.confirm
          ? {
              confirm_token: input.confirm.confirm_token,
              confirm_nonce: input.confirm.confirm_nonce,
            }
          : {},
        input.signal,
      ),
  });
}

export function useDeleteBackupMutation() {
  return useMutation({
    retry: false,
    mutationFn: (input: {
      name: string;
      confirm?: BackupDeleteConfirmation;
      signal?: AbortSignal;
    }) =>
      requestBackupDelete(
        {
          name: input.name,
          ...(input.confirm
            ? {
                confirm_token: input.confirm.confirm_token,
                confirm_nonce: input.confirm.confirm_nonce,
              }
            : {}),
        },
        input.signal,
      ),
  });
}

export function useDownloadBackupMutation() {
  return useMutation({
    retry: false,
    mutationFn: (input: {
      name: string;
      confirm?: BackupDownloadConfirmation;
      signal?: AbortSignal;
    }) =>
      requestBackupDownload(
        {
          name: input.name,
          ...(input.confirm
            ? {
                confirm_token: input.confirm.confirm_token,
                confirm_nonce: input.confirm.confirm_nonce,
              }
            : {}),
        },
        input.signal,
      ),
  });
}
