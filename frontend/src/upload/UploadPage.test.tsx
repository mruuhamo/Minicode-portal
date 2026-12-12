import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import type { UploadDraft } from "../api/types";
import { admin, adminDetail } from "../test/fixtures";
import { renderSection } from "../test/render";
import { API, server } from "../test/server";

const ID = "0123456789abcdef0123456789abcdef";

function draft(over: Partial<UploadDraft> = {}): UploadDraft {
  return {
    id: ID,
    createdBy: "dev.user@localhost",
    createdAt: "2026-01-01T00:00:00Z",
    video: null,
    transcript: { status: "none" },
    ai: null,
    maxVideoBytes: 2048 * 1024 * 1024,
    chunkBytes: 327680,
    folder: "Minicode uploads",
    ...over,
  };
}

const vttDraft = draft({
  transcript: {
    status: "ready",
    fileName: "talk.vtt",
    source: "uploaded-vtt",
    cueCount: 2,
    timed: true,
    preview: [{ start: 1, startLabel: "00:01", speaker: "Ada", text: "Welcome to the Bicep minicode" }],
  },
});

/** Admin /me plus upload endpoints; returns the requests the upload API received. */
function asUploader(transcriptDraft: UploadDraft = vttDraft) {
  const seen: Request[] = [];
  server.use(
    http.get(`${API}/me`, () => HttpResponse.json(admin)),
    http.post(`${API}/manage/uploads`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json(draft(), { status: 201 });
    }),
    http.post(`${API}/manage/uploads/:id/transcript`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json(transcriptDraft);
    }),
    http.post(`${API}/manage/uploads/:id/ai-summary`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json({
        ...transcriptDraft,
        ai: {
          summary: "This minicode covers Bicep modules.",
          takeaways: ["Use modules", "Validate with what-if"],
          title: null,
          presenter: "Ada Lovelace",
          topics: ["azure-platform"],
          contentType: null,
          level: 200,
          model: "mock",
          needsReview: false,
          generatedAt: "2026-01-01T00:00:00Z",
        },
      });
    }),
    http.delete(`${API}/manage/uploads/:id`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json({ cancelled: ID });
    }),
    http.post(`${API}/manage/uploads/:id/save`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json(
        { error: "validation failed", fields: { title: "Title must start with 'Minicode:'" } },
        { status: 400 },
      );
    }),
  );
  return seen;
}

const paths = (seen: Request[]) => seen.map((r) => `${r.method} ${new URL(r.url).pathname}`);

describe("upload page", () => {
  it("is admin only: readers get no Upload button and the route explains the missing role", async () => {
    renderSection("/learning/upload");
    expect(await screen.findByRole("alert")).toHaveTextContent("needs the Learning.Admin role");
    expect(screen.queryByRole("link", { name: "Upload" })).not.toBeInTheDocument();
  });

  it("shows the Upload button to admins and opens the page with the buttons in order", async () => {
    asUploader();
    const user = userEvent.setup();
    renderSection("/learning");
    await user.click(await screen.findByRole("link", { name: "Upload" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Upload a minicode" })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/learning/upload");
    expect(screen.getByRole("button", { name: "Transcribe video" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Upload video transcript" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Add summary and key takeaways" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  });

  it("asks for a transcript before the AI summary and does not call the API", async () => {
    const seen = asUploader();
    const user = userEvent.setup();
    renderSection("/learning/upload");
    await user.click(await screen.findByRole("button", { name: "Let AI create summary and takeaways" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Add a transcript first");
    expect(paths(seen)).toEqual([]);
  });

  it("uploads a .vtt transcript, shows the preview and fills the fields from the AI summary", async () => {
    const seen = asUploader();
    const user = userEvent.setup();
    renderSection("/learning/upload");
    const input = await screen.findByLabelText("Transcript file");
    await user.upload(input, new File(["WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Ada>Welcome"], "talk.vtt", { type: "text/vtt" }));

    expect(await screen.findByText("Welcome to the Bicep minicode")).toBeInTheDocument();
    expect(screen.getByText(/2 transcript lines|talk\.vtt/)).toBeInTheDocument();
    const upload = seen.find((r) => r.url.includes("/transcript"))!;
    expect(new URL(upload.url).searchParams.get("fileName")).toBe("talk.vtt");

    await user.click(screen.getByRole("button", { name: "Let AI create summary and takeaways" }));
    await waitFor(() => expect(screen.getByLabelText("Summary")).toHaveValue("This minicode covers Bicep modules."));
    expect(screen.getByLabelText("Key takeaways (one per line)")).toHaveValue("Use modules\nValidate with what-if");
    expect(screen.getByLabelText("Presenter")).toHaveValue("Ada Lovelace");
    expect(screen.getByLabelText("Level")).toHaveValue("200");
    expect(paths(seen)).toEqual([
      `POST /api/manage/uploads`,
      `POST /api/manage/uploads/${ID}/transcript`,
      `POST /api/manage/uploads/${ID}/ai-summary`,
    ]);
  });

  it("validates required fields inline before calling Save", async () => {
    const seen = asUploader();
    const user = userEvent.setup();
    renderSection("/learning/upload");
    await user.click(await screen.findByRole("button", { name: "Save" }));

    const title = screen.getByLabelText("Title");
    expect(title).toHaveAttribute("aria-invalid", "true");
    expect(title).toHaveAccessibleDescription("Enter a title.");
    expect(screen.getByLabelText("Video file")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(/Add a transcript: transcribe/)).toBeInTheDocument();
    expect(paths(seen).some((p) => p.endsWith("/save"))).toBe(false);
  });

  it("saves a complete draft and opens the new minicode", async () => {
    const ready = draft({
      ...vttDraft,
      video: { fileName: "talk.mp4", size: 10, received: 10, complete: true, itemId: adminDetail.id },
    });
    const seen = asUploader(ready);
    server.use(
      http.post(`${API}/manage/uploads/:id/save`, async ({ request }) => {
        seen.push(request.clone());
        return HttpResponse.json(adminDetail, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    renderSection("/learning/upload");
    await user.upload(await screen.findByLabelText("Transcript file"), new File(["x"], "talk.vtt"));
    await screen.findByText("Welcome to the Bicep minicode");

    await user.type(screen.getByLabelText("Title"), "Minicode: Bicep modules");
    await user.type(screen.getByLabelText("Presenter"), "Ada Lovelace");
    await user.type(screen.getByLabelText("Recording date"), "2026-01-15");
    const topics = screen.getByRole("group", { name: "Tags (topics)" });
    await user.click(within(topics).getAllByRole("checkbox")[0]!);
    await user.selectOptions(screen.getByLabelText("Content type"), within(screen.getByLabelText("Content type")).getAllByRole("option")[1]!);
    await user.selectOptions(screen.getByLabelText("Level"), "200");
    await user.click(screen.getByRole("button", { name: "Add summary and key takeaways" }));
    await user.type(screen.getByLabelText("Summary"), "This minicode covers Bicep modules.");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(`/learning/minicodes/${adminDetail.id}`));
    const save = seen.find((r) => r.url.endsWith("/save"))!;
    const body = (await save.json()) as Record<string, unknown>;
    expect(body).toMatchObject({ title: "Minicode: Bicep modules", presenter: "Ada Lovelace", date: "2026-01-15", level: 200 });
  });

  it("Cancel deletes the draft and returns to the listing", async () => {
    const seen = asUploader();
    const user = userEvent.setup();
    renderSection("/learning/upload");
    await user.upload(await screen.findByLabelText("Transcript file"), new File(["hello"], "notes.txt"));
    await screen.findByText("Welcome to the Bicep minicode");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(/^\/learning\/?$/));
    expect(paths(seen)).toContain(`DELETE /api/manage/uploads/${ID}`);
  });
});
