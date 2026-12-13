import { useEffect, useId, useRef, useState } from "react";
import type { TranscriptSegment } from "../api/types";

export interface TranscriptPanelProps {
  segments: TranscriptSegment[];
  /** false for .txt uploads: rows are plain text without seek buttons. */
  timed: boolean;
  /** Current playback position in seconds (or the last seek target when the player can't report it). */
  currentTime: number;
  onSeek: (seconds: number) => void;
  loading?: boolean;
}

/** Index of the segment playing at `time`: the last one that has started (whole seconds, matching `?t=` links). */
function activeSegment(segments: TranscriptSegment[], time: number): number {
  const next = segments.findIndex((s) => Math.floor(s.start) > time);
  return next === -1 ? segments.length - 1 : next - 1;
}

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

/**
 * The full transcript: every cue on its own row, with no truncation. Timed rows are buttons that seek the player.
 * "Follow along" keeps the playing row visible by scrolling the panel only (never the page), and pauses while the
 * pointer or keyboard focus is inside the panel so it never moves under the user.
 */
export function TranscriptPanel({ segments, timed, currentTime, onSeek, loading }: TranscriptPanelProps) {
  const headingId = useId();
  const [follow, setFollow] = useState(true);
  const [interacting, setInteracting] = useState({ pointer: false, focus: false });
  const listRef = useRef<HTMLOListElement>(null);
  const active = timed ? activeSegment(segments, currentTime) : -1;

  useEffect(() => {
    const list = listRef.current;
    if (!follow || interacting.pointer || interacting.focus || active < 0 || !list) return;
    const row = list.children[active] as HTMLElement | undefined;
    if (!row) return;
    const top = row.offsetTop;
    if (top >= list.scrollTop && top + row.offsetHeight <= list.scrollTop + list.clientHeight) return;
    list.scrollTo?.({ top: Math.max(0, top - list.clientHeight / 3), behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }, [active, follow, interacting.pointer, interacting.focus]);

  return (
    <section className="mcl-chapters mcl-transcript" aria-labelledby={headingId}>
      <div className="mcl-transcript__head">
        <h2 id={headingId}>Transcript</h2>
        {timed && segments.length > 1 && (
          <label className="mcl-transcript__follow">
            <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow along
          </label>
        )}
      </div>
      {loading && (
        <p className="mcl-status" role="status">
          Loading transcript...
        </p>
      )}
      {!loading && segments.length === 0 && <p className="mcl-field__note">No transcript is available for this minicode.</p>}
      {!timed && segments.length > 0 && (
        <p className="mcl-field__note">This transcript has no timestamps, so it can&apos;t jump to a point in the video.</p>
      )}
      {segments.length > 0 && (
        <ol
          ref={listRef}
          className="mcl-transcript__list"
          aria-labelledby={headingId}
          // untimed rows have no buttons: make the scroll area itself reachable by keyboard
          tabIndex={timed ? undefined : 0}
          onPointerEnter={() => setInteracting((s) => ({ ...s, pointer: true }))}
          onPointerLeave={() => setInteracting((s) => ({ ...s, pointer: false }))}
          onFocus={() => setInteracting((s) => ({ ...s, focus: true }))}
          onBlur={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setInteracting((s) => ({ ...s, focus: false }));
          }}
        >
          {segments.map((s, i) => {
            const speaker = s.speaker && s.speaker !== segments[i - 1]?.speaker ? s.speaker : null;
            if (!timed) {
              return (
                <li key={i} className="mcl-chapter mcl-chapter--static">
                  {speaker && <span className="mcl-hit__speakers">{speaker}</span>}
                  <span className="mcl-chapter__preview">{s.text}</span>
                </li>
              );
            }
            const isActive = i === active;
            return (
              <li key={i}>
                <button
                  type="button"
                  className={`mcl-chapter${isActive ? " mcl-chapter--active" : ""}`}
                  aria-current={isActive ? "true" : undefined}
                  onClick={() => onSeek(s.start)}
                >
                  <span className="mcl-hit__time">{s.startLabel}</span>
                  {speaker && <span className="mcl-hit__speakers">{speaker}</span>}
                  <span className="mcl-chapter__preview">{s.text}</span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
