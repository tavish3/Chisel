import type { QueryClient } from "@tanstack/react-query";

/**
 * Remove all user-scoped cached queries without detaching App's active ["auth", "me"] observer.
 */
export function clearUserSessionCache(queryClient: QueryClient): void {
  queryClient.removeQueries({
    predicate: (query) => query.queryKey[0] !== "auth" && query.queryKey[0] !== "presets",
  });
}
