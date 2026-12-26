import type { Query } from "@tanstack/react-query";

export function visiblePolling(intervalMs: number) {
  return <T,>(query: Query<T>): number | false => {
    // Queries pair this with refetchIntervalInBackground: false. Keeping the
    // interval data-driven lets React Query restart it when focus returns.
    return query.state.data === undefined ? false : intervalMs;
  };
}
