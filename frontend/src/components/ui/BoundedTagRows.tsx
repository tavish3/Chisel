import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";

import { cn } from "./utils";

/**
 * Determine whether items wrap past `maxRows` at `containerWidth`.
 * Returns `null` when items fit in `<= maxRows` (natural flex-wrap),
 * or `maxRows` balanced horizontal row index lists when overflow occurs.
 */
export function computeBoundedRows(
  itemWidths: number[],
  containerWidth: number,
  gapPx: number,
  maxRows = 3,
): number[][] | null {
  if (
    itemWidths.length === 0 ||
    containerWidth <= 0 ||
    itemWidths.every((w) => w <= 0)
  ) {
    return null;
  }

  let rowsNeeded = 1;
  let curLineWidth = 0;
  for (const rawWidth of itemWidths) {
    const w = Math.max(0, rawWidth);
    if (curLineWidth === 0) {
      curLineWidth = w;
    } else if (curLineWidth + gapPx + w <= containerWidth) {
      curLineWidth += gapPx + w;
    } else {
      rowsNeeded += 1;
      curLineWidth = w;
    }
  }

  if (rowsNeeded <= maxRows) {
    return null;
  }

  const rows: number[][] = Array.from({ length: maxRows }, () => []);
  const rowWidths: number[] = Array.from({ length: maxRows }, () => 0);

  for (let i = 0; i < itemWidths.length; i += 1) {
    let targetRow = 0;
    for (let r = 1; r < maxRows; r += 1) {
      if (rowWidths[r] < rowWidths[targetRow]) {
        targetRow = r;
      }
    }
    rows[targetRow].push(i);
    const w = Math.max(0, itemWidths[i]);
    rowWidths[targetRow] += (rowWidths[targetRow] > 0 ? gapPx : 0) + w;
  }

  return rows.filter((row) => row.length > 0);
}

interface BoundedTagRowsProps<T> {
  items: T[];
  getKey: (item: T) => string;
  renderItem: (item: T) => ReactNode;
  maxRows?: number;
  gapPx?: number;
  className?: string;
  testId?: string;
}

export function BoundedTagRows<T>({
  items,
  getKey,
  renderItem,
  maxRows = 3,
  gapPx = 8,
  className,
  testId,
}: BoundedTagRowsProps<T>) {
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const itemRefs = useRef<(HTMLSpanElement | null)[]>([]);
  itemRefs.current.length = items.length;
  const [rowDistribution, setRowDistribution] = useState<number[][] | null>(null);
  const [scrollEdges, setScrollEdges] = useState<{ left: boolean; right: boolean }>({
    left: false,
    right: false,
  });

  const updateScrollEdges = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) {
      setScrollEdges({ left: false, right: false });
      return;
    }
    const maxScrollLeft = el.scrollWidth - el.clientWidth;
    if (maxScrollLeft <= 2) {
      setScrollEdges((prev) =>
        !prev.left && !prev.right ? prev : { left: false, right: false },
      );
      return;
    }
    const nextLeft = el.scrollLeft > 2;
    const nextRight = el.scrollLeft < maxScrollLeft - 2;
    setScrollEdges((prev) =>
      prev.left === nextLeft && prev.right === nextRight
        ? prev
        : { left: nextLeft, right: nextRight },
    );
  }, []);

  const recomputeLayout = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    const width = el.clientWidth;
    const widths = items.map((_, idx) => {
      const node = itemRefs.current[idx];
      return node ? node.getBoundingClientRect().width : 0;
    });
    const nextRows = computeBoundedRows(widths, width, gapPx, maxRows);
    setRowDistribution((prev) => {
      if (prev === null && nextRows === null) return prev;
      if (prev !== null && nextRows !== null && prev.length === nextRows.length) {
        const same = prev.every(
          (row, rIdx) =>
            row.length === nextRows[rIdx].length &&
            row.every((val, cIdx) => val === nextRows[rIdx][cIdx]),
        );
        if (same) return prev;
      }
      return nextRows;
    });
  }, [items, gapPx, maxRows]);

  useLayoutEffect(() => {
    recomputeLayout();
  }, [recomputeLayout]);

  useLayoutEffect(() => {
    updateScrollEdges();
  }, [rowDistribution, items, updateScrollEdges]);

  useEffect(() => {
    const el = scrollerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      recomputeLayout();
      updateScrollEdges();
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [recomputeLayout, updateScrollEdges]);

  useEffect(() => {
    const el = scrollerRef.current;
    if (!el || rowDistribution === null) return;
    const onWheel = (e: globalThis.WheelEvent) => {
      const maxScroll = el.scrollWidth - el.clientWidth;
      if (maxScroll <= 2) return;
      if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && e.deltaY !== 0) {
        const next = Math.max(0, Math.min(maxScroll, el.scrollLeft + e.deltaY));
        if (next !== el.scrollLeft) {
          e.preventDefault();
          el.scrollLeft = next;
          updateScrollEdges();
        }
      }
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [rowDistribution, updateScrollEdges]);

  let maskGradient: string | undefined;
  if (scrollEdges.left && scrollEdges.right) {
    maskGradient =
      "linear-gradient(to right, transparent 0%, black 20px, black calc(100% - 20px), transparent 100%)";
  } else if (scrollEdges.right) {
    maskGradient = "linear-gradient(to right, black calc(100% - 24px), transparent 100%)";
  } else if (scrollEdges.left) {
    maskGradient = "linear-gradient(to right, transparent 0%, black 24px)";
  }

  const scrollerStyle: CSSProperties | undefined = maskGradient
    ? { maskImage: maskGradient, WebkitMaskImage: maskGradient }
    : undefined;

  return (
    <div
      ref={scrollerRef}
      data-testid={testId}
      data-overflow-mode={rowDistribution ? "horizontal" : "wrap"}
      onScroll={updateScrollEdges}
      style={scrollerStyle}
      className={cn(
        "w-full min-w-0",
        rowDistribution ? "no-scrollbar overflow-x-auto overflow-y-hidden" : "",
        className,
      )}
    >
      {rowDistribution ? (
        <div className="flex w-max flex-col" style={{ rowGap: `${gapPx}px` }}>
          {rowDistribution.map((rowIndices, rIdx) => (
            <div
              key={rIdx}
              data-testid={testId ? `${testId}-row-${rIdx}` : undefined}
              className="flex flex-nowrap items-center"
              style={{ columnGap: `${gapPx}px` }}
            >
              {rowIndices.map((idx) => {
                const item = items[idx];
                if (item === undefined) return null;
                return (
                  <span
                    key={getKey(item)}
                    ref={(el) => {
                      itemRefs.current[idx] = el;
                    }}
                    className="inline-flex shrink-0"
                  >
                    {renderItem(item)}
                  </span>
                );
              })}
            </div>
          ))}
        </div>
      ) : (
        <div className="flex flex-wrap items-center" style={{ gap: `${gapPx}px` }}>
          {items.map((item, idx) => (
            <span
              key={getKey(item)}
              ref={(el) => {
                itemRefs.current[idx] = el;
              }}
              className="inline-flex shrink-0"
            >
              {renderItem(item)}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
