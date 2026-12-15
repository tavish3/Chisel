import type { LabelHTMLAttributes } from "react";

import { cn } from "./utils";

export function Label({ className, ...props }: LabelHTMLAttributes<HTMLLabelElement>) {
  return (
    <label
      className={cn(
        "block text-xs font-medium tracking-wide uppercase text-[var(--ink-secondary)]",
        className,
      )}
      {...props}
    />
  );
}
