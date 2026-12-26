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
  const data = query.state.data as Partial<BackupResponse> | null | undefined;
  // 2xx 空/损坏响应防御：没有可信快照前不安排轮询，但已有快照后必须
  // 始终返回间隔，由 refetchIntervalInBackground:false 在后台跳过请求；
  // 不要在这里按 visibilityState 返回 false，否则隐藏态收到首包后
  // React Query 不会因 visibilitychange 重算轮询而永久停止。
  if (!data || typeof data !== "object") return false;
  const job = data.job;
  if (!job || typeof job !== "object") return false;
  return job.running === true ? 5_000 : 30_000;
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
