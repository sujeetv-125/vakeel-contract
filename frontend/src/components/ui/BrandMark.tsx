import { Moon, Scale, Sun } from "lucide-react";
import type { ThemeMode } from "../../lib/theme";

interface BrandMarkProps {
  compact?: boolean;
  onClick?: () => void;
}

export function BrandMark({ compact = false, onClick }: BrandMarkProps) {
  const inner = (
    <span className="inline-flex items-center gap-2.5 text-left">
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[4px] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]">
        <Scale className="h-3.5 w-3.5" />
      </span>
      <span className="flex flex-col">
        <span className="font-editorial text-[17px] font-semibold leading-none tracking-tight text-[var(--ink-primary)]">
          Vakeel
        </span>
        {!compact && (
          <span className="mt-0.5 text-[10px] font-medium uppercase tracking-[0.12em] text-[var(--ink-muted)]">
            Contract Review
          </span>
        )}
      </span>
    </span>
  );

  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className="focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-brand)] rounded-[4px]"
      >
        {inner}
      </button>
    );
  }

  return inner;
}

interface ThemeToggleProps {
  theme: ThemeMode;
  onToggle: () => void;
  showLabel?: boolean;
}

export function ThemeToggle({
  theme,
  onToggle,
  showLabel = false,
}: ThemeToggleProps) {
  const isDark = theme === "dark";
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
      aria-pressed={isDark}
      title={isDark ? "Switch to Archival Light mode" : "Switch to Chambers Dark mode"}
      className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-brand)]"
    >
      {isDark ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
      {showLabel && <span>{isDark ? "Light" : "Dark"}</span>}
    </button>
  );
}