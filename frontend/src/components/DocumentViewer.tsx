import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  ChevronDown,
  ChevronUp,
  FileSearch,
  Loader2,
  MapPin,
  Search,
  X,
} from "lucide-react";
import type {
  ContractContentPublic,
  EvidenceSelection,
  ExtractedClause,
} from "../types/api";
import { findClauseSpanInText, formatClauseType } from "../lib/format";

interface DocumentViewerProps {
  content: ContractContentPublic | null;
  loading: boolean;
  clauses?: ExtractedClause[];
  selection: EvidenceSelection | null;
  onSelectEvidence?: (selection: EvidenceSelection) => void;
  onClearSelection: () => void;
}

type HighlightKind = "none" | "evidence" | "search" | "search-active";

interface HighlightSpan {
  start: number;
  end: number;
  kind: Exclude<HighlightKind, "none">;
}

interface TextSegment {
  text: string;
  kind: HighlightKind;
  key: string;
}

const MAX_SEARCH_MATCHES = 400;

function findAllSearchMatches(
  text: string,
  query: string,
): Array<{ start: number; end: number }> {
  const needle = query.trim().toLowerCase();
  if (!needle) return [];
  const haystack = text.toLowerCase();
  const results: Array<{ start: number; end: number }> = [];
  let cursor = 0;

  while (cursor <= haystack.length - needle.length && results.length < MAX_SEARCH_MATCHES) {
    const found = haystack.indexOf(needle, cursor);
    if (found === -1) break;
    results.push({ start: found, end: found + needle.length });
    cursor = found + needle.length;
  }
  return results;
}

function buildSegmentsForSlice(
  sliceText: string,
  sliceOffset: number,
  spans: HighlightSpan[],
): TextSegment[] {
  if (!spans.length) {
    return [{ text: sliceText, kind: "none", key: `plain-${sliceOffset}` }];
  }

  const sliceEnd = sliceOffset + sliceText.length;
  const overlapping = spans
    .filter((s) => s.end > sliceOffset && s.start < sliceEnd)
    .map((s) => ({
      start: Math.max(0, s.start - sliceOffset),
      end: Math.min(sliceText.length, s.end - sliceOffset),
      kind: s.kind,
    }))
    .sort((a, b) => a.start - b.start);

  if (!overlapping.length) {
    return [{ text: sliceText, kind: "none", key: `plain-${sliceOffset}` }];
  }

  const segments: TextSegment[] = [];
  let pos = 0;

  for (const span of overlapping) {
    if (span.start < pos) continue;
    if (span.start > pos) {
      segments.push({
        text: sliceText.slice(pos, span.start),
        kind: "none",
        key: `t-${sliceOffset + pos}`,
      });
    }
    if (span.end > span.start) {
      segments.push({
        text: sliceText.slice(span.start, span.end),
        kind: span.kind,
        key: `h-${span.kind}-${sliceOffset + span.start}-${sliceOffset + span.end}`,
      });
      pos = span.end;
    }
  }

  if (pos < sliceText.length) {
    segments.push({
      text: sliceText.slice(pos),
      kind: "none",
      key: `t-${sliceOffset + pos}`,
    });
  }

  return segments;
}

export function DocumentViewer({
  content,
  loading,
  clauses = [],
  selection,
  onSelectEvidence,
  onClearSelection,
}: DocumentViewerProps) {
  const [searchTerm, setSearchTerm] = useState("");
  const [activeMatchIdx, setActiveMatchIdx] = useState(0);
  const activeMarkRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (selection) {
      setSearchTerm("");
    }
  }, [selection?.id]);

  const trimmedQuery = searchTerm.trim();

  const searchMatches = useMemo(() => {
    if (!content || !trimmedQuery) return [];
    return findAllSearchMatches(content.text_content, trimmedQuery);
  }, [content, trimmedQuery]);

  useEffect(() => {
    setActiveMatchIdx(0);
  }, [trimmedQuery, content?.contract_id]);

  const safeMatchIdx =
    searchMatches.length > 0 ? activeMatchIdx % searchMatches.length : 0;

  const activeSpans = useMemo<HighlightSpan[]>(() => {
    if (!content) return [];

    if (trimmedQuery.length > 0) {
      return searchMatches.map((m, idx) => ({
        start: m.start,
        end: m.end,
        kind: idx === safeMatchIdx ? "search-active" : "search",
      }));
    }

    if (
      selection &&
      selection.charStart != null &&
      selection.charEnd != null &&
      selection.charEnd > selection.charStart
    ) {
      return [
        {
          start: selection.charStart,
          end: selection.charEnd,
          kind: "evidence",
        },
      ];
    }

    if (selection?.clauseNumber) {
      const located = findClauseSpanInText(content.text_content, selection.clauseNumber);
      if (located) {
        return [{ start: located.start, end: located.end, kind: "evidence" }];
      }
    }

    return [];
  }, [content, trimmedQuery, searchMatches, safeMatchIdx, selection]);

  const scrollTargetKey = trimmedQuery
    ? `search-${trimmedQuery}-${safeMatchIdx}`
    : selection
      ? `evidence-${selection.id}`
      : null;

  useEffect(() => {
    if (
      scrollTargetKey &&
      activeMarkRef.current &&
      typeof activeMarkRef.current.scrollIntoView === "function"
    ) {
      activeMarkRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [scrollTargetKey]);

  const stepMatch = (delta: number) => {
    if (searchMatches.length === 0) return;
    setActiveMatchIdx(
      (prev) => (prev + delta + searchMatches.length) % searchMatches.length,
    );
  };

  const renderSegments = (segments: TextSegment[]) =>
    segments.map((seg) => {
      if (seg.kind === "none") {
        return <span key={seg.key}>{seg.text}</span>;
      }
      const isPrimaryTarget = seg.kind === "evidence" || seg.kind === "search-active";
      const cls =
        seg.kind === "evidence"
          ? "evidence-highlight"
          : seg.kind === "search-active"
            ? "search-match-active"
            : "search-match";
      return (
        <mark
          key={seg.key}
          ref={isPrimaryTarget ? activeMarkRef : undefined}
          className={cls}
        >
          {seg.text}
        </mark>
      );
    });

  const hasPdfPages = Boolean(content?.page_offsets.length);
  const jumpableClauses = useMemo(
    () =>
      clauses.filter(
        (c) => (c.char_start != null && c.char_end != null) || Boolean(c.clause_number),
      ),
    [clauses],
  );

  return (
    <section
      aria-label="Source contract document"
      className="flex h-full flex-col border-l border-[var(--border-hairline)] bg-[var(--bg-surface)]"
    >
      {/* Document Pane Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-chrome)] px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <BookOpen className="h-4 w-4 shrink-0 text-[var(--accent-statute)]" />
          <div className="min-w-0">
            <h3 className="truncate text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]">
              Verbatim Source Document
            </h3>
            {content && (
              <p className="font-mono-code tabular-nums text-[10px] text-[var(--ink-muted)]">
                {content.char_count.toLocaleString("en-IN")} chars
                {hasPdfPages ? ` · ${content.page_offsets.length} PDF pages` : ""}
              </p>
            )}
          </div>
        </div>

        {/* Multi-Match Inline Document Search */}
        <div className="flex items-center gap-1.5">
          <div className="relative w-44 sm:w-56">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--ink-subtle)]" />
            <input
              type="text"
              value={searchTerm}
              onChange={(event) => setSearchTerm(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && searchMatches.length > 0) {
                  event.preventDefault();
                  stepMatch(event.shiftKey ? -1 : 1);
                } else if (event.key === "Escape") {
                  setSearchTerm("");
                }
              }}
              placeholder="Find in contract…"
              aria-label="Find in contract"
              className="w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)] py-1.5 pl-8 pr-16 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-subtle)] focus:border-[var(--accent-brand)] focus:outline-none"
            />

            {trimmedQuery && (
              <span
                className={`font-mono-code tabular-nums pointer-events-none absolute right-7 top-1.5 text-[10px] ${
                  searchMatches.length === 0
                    ? "text-[var(--sev-critical-ink)]"
                    : "text-[var(--ink-muted)]"
                }`}
              >
                {searchMatches.length === 0
                  ? "0/0"
                  : `${safeMatchIdx + 1}/${searchMatches.length}`}
              </span>
            )}

            {searchTerm && (
              <button
                type="button"
                onClick={() => setSearchTerm("")}
                className="absolute right-2 top-2 text-[var(--ink-subtle)] hover:text-[var(--ink-primary)]"
                aria-label="Clear search"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {trimmedQuery && searchMatches.length > 1 && (
            <div className="flex items-center rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)]">
              <button
                type="button"
                onClick={() => stepMatch(-1)}
                className="p-1 text-[var(--ink-muted)] transition-colors hover:bg-[var(--bg-surface-subtle)] hover:text-[var(--ink-primary)]"
                aria-label="Previous search match"
                title="Previous match (Shift+Enter)"
              >
                <ChevronUp className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => stepMatch(1)}
                className="border-l border-[var(--border-hairline)] p-1 text-[var(--ink-muted)] transition-colors hover:bg-[var(--bg-surface-subtle)] hover:text-[var(--ink-primary)]"
                aria-label="Next search match"
                title="Next match (Enter)"
              >
                <ChevronDown className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Clause Jump Rail (when extracted clauses exist) */}
      {jumpableClauses.length > 0 && onSelectEvidence && (
        <div className="flex items-center gap-1.5 overflow-x-auto border-b border-[var(--border-subtle)] bg-[var(--bg-surface-subtle)] px-4 py-1.5">
          <span className="shrink-0 font-mono-code text-[10px] uppercase tracking-wider text-[var(--ink-subtle)]">
            Jump:
          </span>
          {jumpableClauses.slice(0, 10).map((clause, idx) => {
            const id = `clause-${idx}-${clause.clause_type}`;
            const isSelected = selection?.id === id && !trimmedQuery;
            return (
              <button
                key={id}
                type="button"
                onClick={() =>
                  onSelectEvidence({
                    id,
                    label: `${formatClauseType(clause.clause_type)}${
                      clause.clause_number ? ` · Clause ${clause.clause_number}` : ""
                    }`,
                    charStart: clause.char_start ?? null,
                    charEnd: clause.char_end ?? null,
                    clauseNumber: clause.clause_number,
                    page: clause.page ?? null,
                    quote: clause.clause_text,
                  })
                }
                className={`shrink-0 rounded-[3px] border px-2 py-0.5 text-[10px] font-medium transition-colors ${
                  isSelected
                    ? "border-[var(--accent-statute)] bg-[var(--accent-statute-bg)] text-[var(--accent-statute)]"
                    : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                }`}
              >
                {clause.clause_number ? `§${clause.clause_number} ` : ""}
                {formatClauseType(clause.clause_type).split("&")[0].trim()}
              </button>
            );
          })}
        </div>
      )}

      {/* Active Evidence Locator Strip */}
      {selection && !trimmedQuery && (
        <div className="animate-fade-in flex items-center justify-between gap-2 border-b border-[var(--accent-statute-border)] bg-[var(--accent-statute-bg)] px-4 py-2 text-xs text-[var(--accent-statute)]">
          <div className="flex min-w-0 items-center gap-2">
            <MapPin className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate font-medium">{selection.label}</span>
            {selection.page != null && (
              <span className="font-mono-code shrink-0 rounded-[3px] border border-[var(--accent-statute-border)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px]">
                Page {selection.page}
              </span>
            )}
            {selection.charStart != null && selection.charEnd != null && (
              <span className="font-mono-code hidden shrink-0 text-[10px] opacity-85 sm:inline">
                chars {selection.charStart}–{selection.charEnd}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClearSelection}
            className="shrink-0 rounded-[3px] p-0.5 hover:bg-[var(--bg-surface)]/50"
            aria-label="Clear highlight"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Source Text Canvas */}
      <div className="flex-1 overflow-y-auto px-5 py-6 sm:px-7">
        {loading ? (
          <div className="flex h-48 items-center justify-center gap-2 text-sm text-[var(--ink-muted)]">
            <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-brand)]" />
            <span>Loading extracted contract text…</span>
          </div>
        ) : !content ? (
          <div className="flex h-48 flex-col items-center justify-center text-center text-[var(--ink-subtle)]">
            <FileSearch className="h-6 w-6" />
            <p className="mt-2 text-xs">Select a contract to inspect its verbatim text.</p>
          </div>
        ) : (
          <article className="mx-auto max-w-[66ch]">
            {hasPdfPages ? (
              <div className="space-y-6">
                {content.page_offsets.map((span) => {
                  const pageSlice = content.text_content.slice(span.start, span.end);
                  const pageSegments = buildSegmentsForSlice(
                    pageSlice,
                    span.start,
                    activeSpans,
                  );

                  return (
                    <div
                      key={span.page}
                      className="border-b border-[var(--border-subtle)] pb-6 last:border-b-0"
                    >
                      <div className="mb-3 flex items-center gap-2">
                        <span className="font-mono-code rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2 py-0.5 text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                          Page {span.page}
                        </span>
                        <div className="h-px flex-1 bg-[var(--border-subtle)]" />
                      </div>
                      <pre className="whitespace-pre-wrap font-sans text-[13.5px] leading-[1.78] text-[var(--ink-primary)]">
                        {renderSegments(pageSegments)}
                      </pre>
                    </div>
                  );
                })}
              </div>
            ) : (
              <pre className="whitespace-pre-wrap font-sans text-[13.5px] leading-[1.78] text-[var(--ink-primary)]">
                {renderSegments(
                  buildSegmentsForSlice(content.text_content, 0, activeSpans),
                )}
              </pre>
            )}
          </article>
        )}
      </div>
    </section>
  );
}