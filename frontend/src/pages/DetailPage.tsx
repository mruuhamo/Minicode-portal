import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ErrorMessage } from "../components/ErrorMessage";
import { ExpiryBadge } from "../components/ExpiryBadge";
import { TagList } from "../components/TagList";
import { TranscriptPanel } from "../components/TranscriptPanel";
import type { TranscriptSegment } from "../api/types";
import { useLearning, useLinks } from "../context";
import { formatDate, formatDuration, formatTimestamp, labelsFrom } from "../format";
import { useAsync } from "../hooks/useAsync";
import { useLabels } from "../hooks/useLabels";
import type { Seek } from "../player/types";
import { VideoPlayer } from "../player/VideoPlayer";

export function DetailPage() {
  const { id = "" } = useParams();
  const { api, player, telemetry } = useLearning();
  const links = useLinks();
  const labels = useLabels() ?? labelsFrom(undefined);
  const [params, setParams] = useSearchParams();
  const t = Math.max(0, Number.parseInt(params.get("t") ?? "0", 10) || 0);

  // nonce 0 = initial position from the URL (no autoplay); every chapter click bumps it so seeking always happens
  const [seek, setSeek] = useState<Seek>({ seconds: t, nonce: 0 });
  const [prevT, setPrevT] = useState(t);
  // playback position reported by the HTML5 player; null until it plays (the Stream iframe never reports it)
  const [playhead, setPlayhead] = useState<number | null>(null);
  if (t !== prevT) {
    setPrevT(t);
    if (t !== seek.seconds) {
      setSeek({ seconds: t, nonce: seek.nonce + 1 });
      setPlayhead(null);
    }
  }

  const { data, error, loading } = useAsync(`minicode:${id}`, (signal) => api.getMinicode(id, signal));
  const transcript = useAsync(`transcript:${id}`, (signal) => api.getTranscript(id, signal));
  const [prevId, setPrevId] = useState(id);
  if (id !== prevId) {
    setPrevId(id);
    setPlayhead(null);
  }

  // fall back to the indexed sections if the full transcript can't be loaded
  const segments: TranscriptSegment[] =
    transcript.data?.segments ??
    (transcript.error && data
      ? data.chapters.map((c) => ({
          start: c.start,
          end: c.end,
          startLabel: c.startLabel,
          speaker: c.speakers.join(", ") || null,
          text: c.preview,
        }))
      : []);
  const timed = transcript.data ? transcript.data.timed : data?.hasTimestamps !== false;

  const headingRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (data) headingRef.current?.focus(); // move focus for screen readers after client-side navigation
  }, [data]);

  const opened = useRef("");
  useEffect(() => {
    if (!data || opened.current === data.id) return;
    opened.current = data.id;
    telemetry({ name: "minicode_open", properties: { minicodeId: data.id, start: seek.seconds } });
  }, [data, seek.seconds, telemetry]);

  const playFrom = (seconds: number) => {
    setSeek((s) => ({ seconds, nonce: s.nonce + 1 }));
    setPlayhead(seconds);
    setPrevT(Math.floor(seconds));
    setParams((p) => {
      const next = new URLSearchParams(p);
      next.set("t", String(Math.floor(seconds)));
      return next;
    }, { replace: true });
  };

  return (
    <div className="mcl-detail">
      <nav aria-label="Breadcrumb" className="mcl-breadcrumb">
        <Link to={links.listing()}>← All minicodes</Link>
      </nav>
      {loading && (
        <p className="mcl-status" role="status">
          Loading...
        </p>
      )}
      {error && <ErrorMessage error={error} />}
      {data && (
        <article aria-labelledby="mcl-detail-title">
          <h1 id="mcl-detail-title" ref={headingRef} tabIndex={-1}>
            {data.title}
          </h1>
          <p className="mcl-card__meta">
            {[data.presenter, formatDate(data.date), formatDuration(data.durationSeconds)].filter(Boolean).join(" · ")}{" "}
            <ExpiryBadge item={data} />
          </p>
          <div className="mcl-detail__layout">
            <div className="mcl-detail__main">
              <VideoPlayer
                options={player}
                minicode={data}
                seek={seek}
                title={`Video: ${data.title}`}
                onTimeUpdate={setPlayhead}
              />
              {seek.seconds > 0 && (
                <p className="mcl-detail__position" aria-live="polite">
                  Starting at {formatTimestamp(seek.seconds)}
                </p>
              )}
              <section aria-labelledby="mcl-summary-heading">
                <h2 id="mcl-summary-heading">Summary</h2>
                <p>{data.summary ?? "No summary yet."}</p>
                {data.takeaways.length > 0 && (
                  <>
                    <h3 id="mcl-takeaways-heading">Key takeaways</h3>
                    <ul className="mcl-takeaways" aria-labelledby="mcl-takeaways-heading">
                      {data.takeaways.map((t) => (
                        <li key={t}>{t}</li>
                      ))}
                    </ul>
                  </>
                )}
              </section>
              <TagList item={data} labels={labels} />
              {data.webUrl && (
                <p>
                  <a href={data.webUrl} target="_blank" rel="noreferrer">
                    Open in Stream
                  </a>
                </p>
              )}
            </div>
            <TranscriptPanel
              segments={segments}
              timed={timed}
              currentTime={playhead ?? seek.seconds}
              onSeek={playFrom}
              loading={transcript.loading}
            />
          </div>
        </article>
      )}
    </div>
  );
}
