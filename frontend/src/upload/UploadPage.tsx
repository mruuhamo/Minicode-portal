import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { ApiError } from "../api/client";
import type { MinicodeDetail, Taxonomy, UploadDraft, UploadSave } from "../api/types";
import { ErrorMessage } from "../components/ErrorMessage";
import { useLearning, useLinks } from "../context";
import { useAsync } from "../hooks/useAsync";
import { VideoPlayer } from "../player/VideoPlayer";

const VIDEO_EXTENSIONS = [".mp4", ".m4v", ".mov", ".webm"];
const TRANSCRIPT_EXTENSIONS = [".vtt", ".docx", ".txt"];
const MAX_TAKEAWAYS = 8;
const MAX_TAKEAWAY_CHARS = 300;
const POLL_MS = 2000;

type Field = "video" | "transcript" | "title" | "presenter" | "date" | "topics" | "contentType" | "level" | "summary" | "takeaways";
type Errors = Partial<Record<Field, string>>;
type Busy = "video" | "transcript" | "summary" | "save" | "cancel" | null;

interface FormState {
  title: string;
  presenter: string;
  date: string;
  topics: string[];
  contentType: string;
  level: string;
  summary: string;
  /** one takeaway per line */
  takeaways: string;
}

const EMPTY: FormState = { title: "", presenter: "", date: "", topics: [], contentType: "", level: "", summary: "", takeaways: "" };
const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);
const extension = (name: string) => (name.match(/\.[^.]+$/)?.[0] ?? "").toLowerCase();
const mb = (bytes: number) => `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
const errorOf = (e: unknown) => (e instanceof Error ? e : new Error(String(e)));
const NEED_TRANSCRIPT = "Add a transcript first: transcribe the video or upload a transcript file. The AI summary is made from the transcript.";

/** Required fields, checked before Save (the API checks the same and answers with `fields`). */
function validateUpload(form: FormState, draft: UploadDraft | null): Errors {
  const errors: Errors = {};
  if (!draft?.video?.complete) errors.video = "Upload the video.";
  if (draft?.transcript.status !== "ready") errors.transcript = "Add a transcript: transcribe the video or upload a transcript file.";
  if (!form.title.trim()) errors.title = "Enter a title.";
  if (!form.presenter.trim()) errors.presenter = "Enter the presenter.";
  if (!form.date) errors.date = "Choose the recording date.";
  if (form.topics.length === 0) errors.topics = "Choose at least one topic.";
  if (!form.contentType) errors.contentType = "Choose a content type.";
  if (!form.level) errors.level = "Choose a level.";
  if (!form.summary.trim()) errors.summary = "Add a summary, or let AI create one.";
  const takeaways = lines(form.takeaways);
  if (takeaways.length > MAX_TAKEAWAYS) errors.takeaways = `At most ${MAX_TAKEAWAYS} key takeaways.`;
  else if (takeaways.some((t) => t.length > MAX_TAKEAWAY_CHARS)) errors.takeaways = `Keep each takeaway under ${MAX_TAKEAWAY_CHARS} characters.`;
  return errors;
}

/** The uploaded video as a minicode, so the page uses the same player as the detail page. */
function playerItem(draft: UploadDraft): MinicodeDetail | null {
  const v = draft.video;
  if (!v?.complete || !v.itemId) return null;
  return {
    id: v.itemId,
    title: v.fileName,
    summary: null,
    presenter: null,
    date: null,
    topics: [],
    contentType: null,
    level: null,
    language: null,
    keywords: [],
    webUrl: v.webUrl ?? null,
    durationSeconds: null,
    takeaways: [],
    recordedAt: null,
    embedUrl: v.embedUrl ?? null,
    transcriptSource: null,
    chunkCount: null,
    chapters: [],
  };
}

/**
 * Upload a minicode that wasn't ingested from the Teams channel (Learning.Admin only): video to the SharePoint
 * "Minicode uploads" folder, a transcript (Speech or an uploaded .vtt/.docx/.txt), summary and takeaways (typed or
 * AI-generated), tags and details. Save publishes it right away; Cancel deletes the draft and the uploaded files.
 */
export function UploadPage() {
  const { taxonomy } = useLearning();
  const tax = useAsync("taxonomy", () => taxonomy());
  return (
    <div className="mcl-detail mcl-upload">
      <UploadForm taxonomy={tax.data} />
      {tax.error && <ErrorMessage error={tax.error} />}
    </div>
  );
}

function UploadForm({ taxonomy }: { taxonomy: Taxonomy | undefined }) {
  const { api, player } = useLearning();
  const links = useLinks();
  const navigate = useNavigate();

  const [draft, setDraft] = useState<UploadDraft | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [errors, setErrors] = useState<Errors>({});
  const [showSummary, setShowSummary] = useState(false);
  const [busy, setBusy] = useState<Busy>(null);

  const [videoStatus, setVideoStatus] = useState("");
  const [progress, setProgress] = useState<{ sent: number; total: number } | null>(null);
  const [videoError, setVideoError] = useState<Error | undefined>();
  const [transcriptStatus, setTranscriptStatus] = useState("");
  const [transcriptError, setTranscriptError] = useState<Error | undefined>();
  const [summaryStatus, setSummaryStatus] = useState("");
  const [summaryError, setSummaryError] = useState<Error | undefined>();
  const [saveStatus, setSaveStatus] = useState("");
  const [saveError, setSaveError] = useState<Error | undefined>();

  const transcriptInput = useRef<HTMLInputElement>(null);
  const creating = useRef<Promise<UploadDraft> | null>(null);
  // the draft to clean up when the page is left without Save or Cancel
  const pending = useRef<string | null>(null);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => (e[key] ? { ...e, [key]: undefined } : e));
  };
  const setError = (field: Field, message: string | undefined) => setErrors((e) => ({ ...e, [field]: message }));

  async function ensureDraft(): Promise<UploadDraft> {
    if (draft) return draft;
    creating.current ??= api.createUpload().then((d) => {
      pending.current = d.id;
      setDraft(d);
      return d;
    });
    try {
      return await creating.current;
    } catch (e) {
      creating.current = null;
      throw e;
    }
  }

  useEffect(
    () => () => {
      // leaving the page (e.g. browser back) counts as Cancel: delete the unsaved draft and its files
      if (pending.current) void api.cancelUpload(pending.current).catch(() => undefined);
    },
    [api],
  );

  // a running Speech job: refresh the draft until the transcript is ready or failed
  const transcribing = draft?.transcript.status === "transcribing";
  useEffect(() => {
    if (!transcribing || !draft) return;
    const ac = new AbortController();
    const timer = window.setTimeout(() => {
      api.getUpload(draft.id, ac.signal).then(
        (d) => {
          setDraft(d);
          if (d.transcript.status === "ready") setTranscriptStatus(transcriptReadyText(d));
          else if (d.transcript.status === "failed") setTranscriptStatus("");
        },
        (e: unknown) => {
          if (!ac.signal.aborted) setTranscriptError(errorOf(e));
        },
      );
    }, POLL_MS);
    return () => {
      ac.abort();
      window.clearTimeout(timer);
    };
  }, [api, transcribing, draft]);

  async function onVideo(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setVideoError(undefined);
    setError("video", undefined);
    if (!VIDEO_EXTENSIONS.includes(extension(file.name))) {
      setError("video", `Choose a video file (${VIDEO_EXTENSIONS.join(", ")}).`);
      return;
    }
    setBusy("video");
    setVideoStatus(`Uploading ${file.name}...`);
    try {
      const d = await ensureDraft();
      if (file.size > d.maxVideoBytes) {
        setVideoStatus("");
        setError("video", `The video is ${mb(file.size)}; the limit is ${mb(d.maxVideoBytes)}.`);
        return;
      }
      setProgress({ sent: 0, total: file.size });
      const done = await api.uploadVideo(d.id, file, d.chunkBytes, (sent) => setProgress({ sent, total: file.size }));
      setDraft(done);
      setVideoStatus(`Uploaded ${file.name} (${mb(file.size)}) to "${done.folder}".`);
      setForm((f) => (f.title.trim() ? f : { ...f, title: file.name.replace(/\.[^.]+$/, "") }));
    } catch (err) {
      setVideoStatus("");
      setVideoError(errorOf(err));
    } finally {
      setProgress(null);
      setBusy(null);
    }
  }

  async function onTranscribe() {
    if (!draft?.video?.complete) {
      setError("transcript", "Upload the video first, then transcribe it.");
      return;
    }
    setBusy("transcript");
    setTranscriptError(undefined);
    setError("transcript", undefined);
    setTranscriptStatus("Starting transcription...");
    try {
      const d = await api.transcribeUpload(draft.id);
      setDraft(d);
      setTranscriptStatus(
        d.transcript.status === "ready" ? transcriptReadyText(d) : "Transcribing the video. This can take a few minutes for a long recording...",
      );
    } catch (err) {
      setTranscriptStatus("");
      setTranscriptError(errorOf(err));
    } finally {
      setBusy(null);
    }
  }

  async function onTranscriptFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setTranscriptError(undefined);
    if (!TRANSCRIPT_EXTENSIONS.includes(extension(file.name))) {
      setError("transcript", `Choose a transcript file (${TRANSCRIPT_EXTENSIONS.join(", ")}).`);
      return;
    }
    setError("transcript", undefined);
    setBusy("transcript");
    setTranscriptStatus(`Reading ${file.name}...`);
    try {
      const d = await api.uploadTranscript((await ensureDraft()).id, file);
      setDraft(d);
      setTranscriptStatus(transcriptReadyText(d));
    } catch (err) {
      setTranscriptStatus("");
      setTranscriptError(errorOf(err));
    } finally {
      setBusy(null);
    }
  }

  async function onAiSummary() {
    setSummaryError(undefined);
    setSummaryStatus("");
    if (!draft || draft.transcript.status !== "ready") {
      setSummaryError(new Error(NEED_TRANSCRIPT));
      return;
    }
    setBusy("summary");
    setSummaryStatus("Creating the summary and key takeaways with AI...");
    try {
      const d = await api.aiSummaryUpload(draft.id, {
        title: form.title.trim() || undefined,
        presenter: form.presenter.trim() || undefined,
        date: form.date || undefined,
      });
      setDraft(d);
      const ai = d.ai;
      if (ai) {
        // summary and takeaways are replaced; the other AI values only fill fields that are still empty
        setForm((f) => ({
          ...f,
          summary: ai.summary ?? f.summary,
          takeaways: ai.takeaways.length ? ai.takeaways.join("\n") : f.takeaways,
          title: f.title.trim() ? f.title : (ai.title ?? f.title),
          presenter: f.presenter.trim() ? f.presenter : (ai.presenter ?? f.presenter),
          topics: f.topics.length ? f.topics : ai.topics,
          contentType: f.contentType || (ai.contentType ?? ""),
          level: f.level || (ai.level == null ? "" : String(ai.level)),
        }));
        setErrors((x) => ({ ...x, summary: undefined, takeaways: undefined }));
      }
      setShowSummary(true);
      setSummaryStatus("AI summary and key takeaways added. Check and edit them before saving.");
    } catch (err) {
      setSummaryStatus("");
      setSummaryError(err instanceof ApiError && err.fields?.transcript ? new Error(NEED_TRANSCRIPT) : errorOf(err));
    } finally {
      setBusy(null);
    }
  }

  async function onSave(e: FormEvent) {
    e.preventDefault();
    setSaveError(undefined);
    const problems = validateUpload(form, draft);
    setErrors(problems);
    if (Object.values(problems).some(Boolean)) {
      if (problems.summary) setShowSummary(true);
      setSaveStatus(`Check the highlighted fields (${Object.values(problems).filter(Boolean).length}).`);
      return;
    }
    const body: UploadSave = {
      title: form.title.trim(),
      presenter: form.presenter.trim(),
      date: form.date,
      topics: form.topics,
      contentType: form.contentType,
      level: Number(form.level),
      summary: form.summary.trim(),
      takeaways: lines(form.takeaways),
    };
    setBusy("save");
    setSaveStatus("Saving and publishing...");
    try {
      const saved = await api.saveUpload(draft!.id, body);
      pending.current = null;
      navigate(links.detail(saved.id));
    } catch (err) {
      if (err instanceof ApiError && err.fields) {
        setErrors(err.fields as Errors);
        if (err.fields.summary) setShowSummary(true);
        setSaveStatus("Check the highlighted fields.");
      } else {
        setSaveStatus("");
        setSaveError(errorOf(err));
      }
      setBusy(null);
    }
  }

  async function onCancel() {
    setBusy("cancel");
    setSaveError(undefined);
    try {
      const id = pending.current;
      if (id) {
        setSaveStatus("Removing the unsaved upload...");
        await api.cancelUpload(id).catch((err: unknown) => {
          if (!(err instanceof ApiError && err.status === 404)) throw err;
        });
        pending.current = null;
      }
      navigate(links.listing());
    } catch (err) {
      setSaveStatus("");
      setSaveError(errorOf(err));
      setBusy(null);
    }
  }

  const fieldProps = (field: Field) =>
    errors[field] ? { "aria-invalid": true as const, "aria-describedby": `mcl-u-${field}-error` } : {};
  const fieldError = (field: Field) =>
    errors[field] ? (
      <p id={`mcl-u-${field}-error`} className="mcl-field__error">
        {errors[field]}
      </p>
    ) : null;

  const item = draft ? playerItem(draft) : null;
  const transcript = draft?.transcript;
  const working = busy !== null;
  const summaryOpen = showSummary || Boolean(form.summary) || Boolean(errors.summary);
  const percent = progress ? Math.round((progress.sent / progress.total) * 100) : 0;

  return (
    <>
      <nav aria-label="Breadcrumb" className="mcl-breadcrumb">
        <Link to={links.listing()}>← All minicodes</Link>
      </nav>
      <form className="mcl-upload__form" onSubmit={(e) => void onSave(e)} noValidate aria-labelledby="mcl-upload-title">
        <h1 id="mcl-upload-title">Upload a minicode</h1>
        <p className="mcl-lead">
          For recordings that weren't picked up from the Teams channel. The video is stored in the SharePoint folder
          {draft ? ` "${draft.folder}"` : " for uploads"} and the minicode is published when you save.
        </p>

        <section className="mcl-upload__section" aria-labelledby="mcl-u-video-heading">
          <h2 id="mcl-u-video-heading">Video</h2>
          {item ? (
            <VideoPlayer options={player} minicode={item} seek={{ seconds: 0, nonce: 0 }} title={`Video: ${item.title}`} />
          ) : (
            <div className="mcl-upload__placeholder">
              <span>No video yet</span>
            </div>
          )}
          <div className="mcl-field">
            <label htmlFor="mcl-u-video">{item ? "Replace the video" : "Video file"}</label>
            <input
              id="mcl-u-video"
              type="file"
              accept={`${VIDEO_EXTENSIONS.join(",")},video/*`}
              disabled={working}
              onChange={(e) => void onVideo(e)}
              {...fieldProps("video")}
            />
            <p className="mcl-field__note">
              {VIDEO_EXTENSIONS.join(", ")}
              {draft ? `, up to ${mb(draft.maxVideoBytes)}` : ""}. Large files are uploaded in parts.
            </p>
            {fieldError("video")}
          </div>
          {progress && (
            <progress className="mcl-upload__progress" max={progress.total} value={progress.sent} aria-label="Video upload progress">
              {percent}%
            </progress>
          )}
          <p className="mcl-status" role="status" aria-live="polite">
            {videoStatus}
            {progress ? ` ${percent}%` : ""}
          </p>
          {videoError && <ErrorMessage error={videoError} />}
        </section>

        <section className="mcl-upload__section" aria-labelledby="mcl-u-transcript-heading">
          <h2 id="mcl-u-transcript-heading">Transcript</h2>
          <div className="mcl-upload__buttons">
            <button
              type="button"
              className="mcl-button mcl-button--primary"
              disabled={working || transcribing || !draft?.video?.complete}
              aria-describedby="mcl-u-transcribe-help"
              onClick={() => void onTranscribe()}
            >
              Transcribe video
            </button>
            <button
              type="button"
              className="mcl-button"
              disabled={working || transcribing}
              aria-describedby="mcl-u-transcript-help"
              onClick={() => transcriptInput.current?.click()}
            >
              Upload video transcript
            </button>
            <input
              ref={transcriptInput}
              type="file"
              className="mcl-visually-hidden"
              tabIndex={-1}
              aria-label="Transcript file"
              accept={TRANSCRIPT_EXTENSIONS.join(",")}
              onChange={(e) => void onTranscriptFile(e)}
            />
          </div>
          <p id="mcl-u-transcribe-help" className="mcl-field__note">
            Transcribe video: Azure AI Speech creates a timed transcript (Finnish or English) from the uploaded video.
          </p>
          <p id="mcl-u-transcript-help" className="mcl-field__note">
            Upload video transcript: .vtt, .docx (Teams transcript download) or .txt. A .txt file has no timestamps, so
            viewers can't jump to a point in the video from it.
          </p>
          {fieldError("transcript")}
          <p className="mcl-status" role="status" aria-live="polite">
            {transcribing && <span className="mcl-spinner" aria-hidden="true" />}
            {transcriptStatus}
          </p>
          {transcript?.status === "failed" && (
            <p className="mcl-error" role="alert">
              Transcription failed: {transcript.error ?? "unknown error"}. Try again or upload a transcript file.
            </p>
          )}
          {transcriptError && <ErrorMessage error={transcriptError} />}
          {draft && transcript?.status === "ready" && <TranscriptPreview draft={draft} />}
        </section>

        <section className="mcl-upload__section" aria-labelledby="mcl-u-summary-heading">
          <h2 id="mcl-u-summary-heading">Summary and key takeaways</h2>
          <div className="mcl-upload__buttons">
            <button
              type="button"
              className="mcl-button"
              aria-expanded={summaryOpen}
              aria-controls="mcl-u-summary-fields"
              disabled={working}
              onClick={() => setShowSummary(true)}
            >
              Add summary and key takeaways
            </button>
            <button type="button" className="mcl-button mcl-button--primary" disabled={working || transcribing} onClick={() => void onAiSummary()}>
              Let AI create summary and takeaways
            </button>
          </div>
          <p className="mcl-status" role="status" aria-live="polite">
            {summaryStatus}
          </p>
          {summaryError && <ErrorMessage error={summaryError} />}
          <div id="mcl-u-summary-fields" hidden={!summaryOpen}>
            <div className="mcl-field">
              <label htmlFor="mcl-u-summary">Summary</label>
              <textarea
                id="mcl-u-summary"
                rows={6}
                maxLength={2000}
                value={form.summary}
                onChange={(e) => set("summary", e.target.value)}
                {...fieldProps("summary")}
              />
              <p className="mcl-field__note">4-6 sentences in English: what the recording covers and what viewers learn.</p>
              {fieldError("summary")}
            </div>
            <div className="mcl-field">
              <label htmlFor="mcl-u-takeaways">Key takeaways (one per line)</label>
              <textarea
                id="mcl-u-takeaways"
                rows={5}
                maxLength={2500}
                value={form.takeaways}
                onChange={(e) => set("takeaways", e.target.value)}
                {...fieldProps("takeaways")}
              />
              <p className="mcl-field__note">Optional: 3-5 recommended, at most {MAX_TAKEAWAYS}.</p>
              {fieldError("takeaways")}
            </div>
          </div>
        </section>

        {taxonomy && (
          <fieldset className="mcl-field mcl-topics mcl-upload__section" {...fieldProps("topics")}>
            <legend>Tags (topics)</legend>
            <div className="mcl-topics__grid">
              {taxonomy.topic.map((t) => (
                <label key={t.id} className="mcl-check">
                  <input
                    type="checkbox"
                    checked={form.topics.includes(t.id)}
                    onChange={(e) => set("topics", e.target.checked ? [...form.topics, t.id] : form.topics.filter((x) => x !== t.id))}
                  />
                  {t.label}
                </label>
              ))}
            </div>
            {fieldError("topics")}
          </fieldset>
        )}

        <section className="mcl-upload__section" aria-labelledby="mcl-u-details-heading">
          <h2 id="mcl-u-details-heading">Details</h2>
          <div className="mcl-field">
            <label htmlFor="mcl-u-title">Title</label>
            <input id="mcl-u-title" value={form.title} maxLength={200} onChange={(e) => set("title", e.target.value)} {...fieldProps("title")} />
            <p className="mcl-field__note">A short, descriptive title without dates or "Minicode" prefixes (see the naming convention).</p>
            {fieldError("title")}
          </div>
          <div className="mcl-field-row">
            <div className="mcl-field">
              <label htmlFor="mcl-u-presenter">Presenter</label>
              <input
                id="mcl-u-presenter"
                value={form.presenter}
                maxLength={200}
                onChange={(e) => set("presenter", e.target.value)}
                {...fieldProps("presenter")}
              />
              {fieldError("presenter")}
            </div>
            <div className="mcl-field">
              <label htmlFor="mcl-u-date">Recording date</label>
              <input id="mcl-u-date" type="date" value={form.date} onChange={(e) => set("date", e.target.value)} {...fieldProps("date")} />
              {fieldError("date")}
            </div>
          </div>
          {taxonomy && (
            <div className="mcl-field-row">
              <div className="mcl-field">
                <label htmlFor="mcl-u-type">Content type</label>
                <select id="mcl-u-type" value={form.contentType} onChange={(e) => set("contentType", e.target.value)} {...fieldProps("contentType")}>
                  <option value="">Choose...</option>
                  {taxonomy.content_type.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.label}
                    </option>
                  ))}
                </select>
                {fieldError("contentType")}
              </div>
              <div className="mcl-field">
                <label htmlFor="mcl-u-level">Level</label>
                <select id="mcl-u-level" value={form.level} onChange={(e) => set("level", e.target.value)} {...fieldProps("level")}>
                  <option value="">Choose...</option>
                  {taxonomy.level.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.label}
                    </option>
                  ))}
                </select>
                {fieldError("level")}
              </div>
            </div>
          )}
        </section>

        <div className="mcl-upload__footer">
          <p className="mcl-status" role="status" aria-live="polite">
            {saveStatus}
          </p>
          {saveError && <ErrorMessage error={saveError} />}
          <div className="mcl-upload__actions">
            <button type="button" className="mcl-button" disabled={busy === "save" || busy === "cancel"} onClick={() => void onCancel()}>
              Cancel
            </button>
            <button type="submit" className="mcl-button mcl-button--primary" disabled={working}>
              Save
            </button>
          </div>
        </div>
      </form>
    </>
  );
}

function transcriptReadyText(d: UploadDraft): string {
  const t = d.transcript;
  const what = t.fileName ? `Transcript ${t.fileName}` : "Transcript";
  const parts = [`${t.cueCount ?? 0} ${t.timed === false ? "paragraphs" : "segments"}`];
  if (t.language) parts.push(t.language);
  if (t.timed === false) parts.push("no timestamps");
  return `${what} attached (${parts.join(", ")}).`;
}

function TranscriptPreview({ draft }: { draft: UploadDraft }) {
  const t = draft.transcript;
  if (!t.preview?.length) return null;
  return (
    <div className="mcl-upload__transcript">
      <h3 id="mcl-u-preview-heading">
        Transcript preview <span className="mcl-field__note">({sourceLabel(t.source ?? "")})</span>
      </h3>
      <ol aria-labelledby="mcl-u-preview-heading">
        {t.preview.map((c, i) => (
          <li key={i}>
            {c.startLabel && <span className="mcl-hit__time">{c.startLabel}</span>}
            {c.speaker && <span className="mcl-hit__speakers">{c.speaker}</span>}
            <span className="mcl-upload__cue">{c.text}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function sourceLabel(source: string): string {
  if (source === "uploaded-text") return "plain text, no timestamps";
  if (source.startsWith("uploaded")) return "uploaded file";
  if (source.includes("speech")) return "Azure AI Speech";
  return source || "transcript";
}
