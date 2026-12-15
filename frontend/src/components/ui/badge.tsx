import type { HTMLAttributes } from "react";

import { cn } from "./utils";

type BadgeVariant = "default" | "accent" | "success" | "warning" | "danger";

interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
}

const badgeStyles: Record<BadgeVariant, string> = {
  default: "bg-[var(--bg-subtle)] text-[var(--ink-secondary)] border-[var(--border-hairline)]",
  accent: "bg-[#FCECE9] text-[var(--accent-primary)] border-[#F2C7BF]",
  success: "bg-[var(--signal-green-bg)] text-[var(--signal-green)] border-[#C3E3D1]",
  warning: "bg-[var(--signal-amber-bg)] text-[var(--signal-amber)] border-[#EED9B3]",
  danger: "bg-[var(--signal-red-bg)] text-[var(--signal-red)] border-[#F0C6C5]",
};

export function Badge({ variant = "default", className, ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium",
        badgeStyles[variant],
        className,
      )}
      {...props}
    />
  );
}
