import { Button } from "./button";
import { cn } from "./utils";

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
