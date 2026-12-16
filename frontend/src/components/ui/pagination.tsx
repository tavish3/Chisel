import { useCallback, useLayoutEffect, useRef } from "react";

import { Button } from "./button";
import { cn } from "./utils";

export function scrollPageToBottom(): void {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return;
  }
  const targetTop = Math.max(
    document.body?.scrollHeight ?? 0,
    document.documentElement?.scrollHeight ?? 0,
  );
  if (typeof window.scrollTo === "function") {
    window.scrollTo({ top: targetTop, behavior: "auto" });
  }
}

export function usePaginationScroll(
  page: number,
  isReady = true,
): {
  requestScrollForPage: (nextPage: number) => void;
  cancelPendingScroll: () => void;
} {
  const pendingPageRef = useRef<number | null>(null);

  const requestScrollForPage = useCallback((nextPage: number) => {
    pendingPageRef.current = nextPage;
  }, []);

  const cancelPendingScroll = useCallback(() => {
    pendingPageRef.current = null;
  }, []);

  useLayoutEffect(() => {
    if (isReady && pendingPageRef.current === page) {
      pendingPageRef.current = null;
      scrollPageToBottom();
    }
  }, [page, isReady]);

  return { requestScrollForPage, cancelPendingScroll };
}

interface PaginationProps {
  page: number;
  totalPages: number;
  onPageChange: (nextPage: number) => void;
  className?: string;
  labelPrefix?: string;
}

export function Pagination({
  page,
  totalPages,
  onPageChange,
  className,
  labelPrefix,
}: PaginationProps) {
  if (totalPages <= 1) {
    return null;
  }

  return (
    <div
      className={cn(
        "flex items-center justify-between text-xs text-[var(--ink-secondary)]",
        className,
      )}
    >
      <span className="font-mono-tabular">
        {labelPrefix ? `${labelPrefix} · ` : ""}Page {page} of {totalPages}
      </span>
      <div className="flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={page <= 1}
          onClick={() => onPageChange(Math.max(1, page - 1))}
        >
          Previous
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={page >= totalPages}
          onClick={() => onPageChange(Math.min(totalPages, page + 1))}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
