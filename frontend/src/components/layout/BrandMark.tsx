import { cn } from "../ui/utils";

interface BrandMarkProps {
  size?: "sm" | "md" | "lg";
  className?: string;
}

const iconSizes = {
  sm: "h-7 w-7",
  md: "h-8 w-8",
  lg: "h-10 w-10",
};

const textSizes = {
  sm: "text-2xl",
  md: "text-[26px]",
  lg: "text-3xl",
};

export function BrandMark({ size = "md", className }: BrandMarkProps) {
  return (
    <span className={cn("inline-flex items-center gap-2.5 select-none", className)}>
      <img
        src="/Chisel.png"
        alt="Chisel"
        className={cn(
          "rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-0.5 object-contain",
          iconSizes[size],
        )}
      />
      <span
        className={cn(
          "font-editorial font-normal tracking-tight text-[var(--ink-primary)] leading-none",
          textSizes[size],
        )}
      >
        Chisel
      </span>
    </span>
  );
}
