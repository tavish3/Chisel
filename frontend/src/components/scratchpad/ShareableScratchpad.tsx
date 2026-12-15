import CodeMirror from "@uiw/react-codemirror";

import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { cn } from "../ui/utils";

interface ShareableScratchpadProps {
  value: string;
  onChange: (nextValue: string) => void;
  shared: boolean;
  onToggleShared: (nextShared: boolean) => void;
  onClose: () => void;
}

export function ShareableScratchpad({
  value,
  onChange,
  shared,
  onToggleShared,
  onClose,
}: ShareableScratchpadProps) {
  return (
    <aside
      aria-label="Interview Scratchpad"
      className="flex h-full flex-col overflow-hidden rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-[var(--ink-primary)]">Scratchpad</span>
          <Badge variant={shared ? "accent" : "default"}>
            {shared ? "Shared with interviewer" : "Private notes"}
          </Badge>
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            role="switch"
            aria-checked={shared}
            onClick={() => onToggleShared(!shared)}
            className="flex items-center gap-2 text-xs font-medium text-[var(--ink-primary)] cursor-pointer"
          >
            <span>Share with Interviewer</span>
            <span
              className={cn(
                "relative inline-flex h-5 w-9 shrink-0 rounded-full border transition-colors",
                shared
                  ? "border-[var(--accent-primary)] bg-[var(--accent-primary)]"
                  : "border-[var(--border-hairline)] bg-[var(--bg-surface)]",
              )}
            >
              <span
                className={cn(
                  "pointer-events-none inline-block h-4 w-4 translate-y-[1px] rounded-full transition-transform",
                  shared
                    ? "translate-x-4 bg-white"
                    : "translate-x-0.5 bg-[var(--ink-secondary)]",
                )}
              />
            </span>
          </button>
          <Button variant="ghost" size="sm" onClick={onClose}>
            Hide
          </Button>
        </div>
      </div>

      <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)]/60 px-4 py-2 text-xs text-[var(--ink-secondary)]">
        Draft pseudo-code, SQL, system outlines, or metric trees. Only sent on submit when
        &ldquo;Share with Interviewer&rdquo; is enabled.
      </div>

      <div className="min-h-[340px] flex-1 overflow-auto font-mono-tabular text-xs">
        <CodeMirror
          value={value}
          height="380px"
          placeholder="// Sketch system components, pseudo-code, queries, or structured notes..."
          onChange={onChange}
          basicSetup={{
            lineNumbers: true,
            highlightActiveLineGutter: true,
            foldGutter: false,
            autocompletion: false,
          }}
        />
      </div>
    </aside>
  );
}
