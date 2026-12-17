export interface BarSegment {
  id: string;
  label: string;
  count: number;
  color: string;
}

interface ProportionalBarProps {
  segments: BarSegment[];
  height?: number;
  ariaLabel: string;
}

export function ProportionalBar({
  segments,
  height = 6,
  ariaLabel,
}: ProportionalBarProps) {
  const total = segments.reduce((sum, seg) => sum + seg.count, 0);

  if (total === 0) {
    return (
      <div
        role="img"
        aria-label={ariaLabel}
        style={{ height }}
        className="w-full overflow-hidden rounded-[2px] bg-[var(--border-subtle)]"
      />
    );
  }

  return (
    <div
      role="img"
      aria-label={ariaLabel}
      style={{ height }}
      className="flex w-full overflow-hidden rounded-[2px] bg-[var(--border-subtle)]"
    >
      {segments
        .filter((seg) => seg.count > 0)
        .map((seg) => (
          <div
            key={seg.id}
            style={{
              width: `${(seg.count / total) * 100}%`,
              backgroundColor: seg.color,
            }}
            title={`${seg.label}: ${seg.count}`}
            className="h-full transition-all duration-300"
          />
        ))}
    </div>
  );
}