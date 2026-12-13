import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeAll, describe, expect, it } from "vitest";
import { transcript } from "../test/fixtures";
import { renderSection } from "../test/render";
import { API, server } from "../test/server";

beforeAll(() => {
  // jsdom has no media pipeline: make metadata "loaded" so seeking applies immediately
  Object.defineProperty(HTMLMediaElement.prototype, "readyState", { configurable: true, get: () => 4 });
  Object.defineProperty(HTMLMediaElement.prototype, "play", { configurable: true, value: () => Promise.resolve() });
});

describe("DetailPage", () => {
  it("shows summary, tags and seeks the HTML5 player to ?t", async () => {
    const user = userEvent.setup();
    renderSection("/learning/minicodes/01MOCKBICEP?t=125", { player: "html5", demoVideoUrl: "/demo.mp4" });

    expect(await screen.findByRole("heading", { level: 1, name: "Minicode: Bicep private registry" })).toBeInTheDocument();
    expect(screen.getByText(/publish and consume Bicep modules/)).toBeInTheDocument();
    const takeaways = screen.getByRole("list", { name: "Key takeaways" });
    expect(takeaways.querySelectorAll("li")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "Demo / tool walkthrough" })).toHaveAttribute("href", "/learning/?contentType=demo");
    const video = screen.getByLabelText("Video: Minicode: Bicep private registry") as HTMLVideoElement;
    await waitFor(() => expect(video.currentTime).toBe(125));
    expect(screen.getByRole("button", { name: /02:05/ })).toHaveAttribute("aria-current", "true");

    await user.click(screen.getByRole("button", { name: /00:00/ }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/learning/minicodes/01MOCKBICEP?t=0"));
    expect(video.currentTime).toBe(0);
  });

  it("shows the full transcript and highlights the row that is playing", async () => {
    const user = userEvent.setup();
    renderSection("/learning/minicodes/01MOCKBICEP", { player: "html5", demoVideoUrl: "/demo.mp4" });

    const list = await screen.findByRole("list", { name: "Transcript" });
    const rows = within(list).getAllByRole("button");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent(/Today we look at module versioning\..*end of cue\.$/); // not truncated
    expect(within(list).getAllByText("Aino Virtanen")).toHaveLength(1); // speaker only when it changes
    expect(rows[0]).toHaveAttribute("aria-current", "true");

    const video = screen.getByLabelText("Video: Minicode: Bicep private registry") as HTMLVideoElement;
    video.currentTime = 130;
    fireEvent.timeUpdate(video);
    await waitFor(() => expect(rows[2]).toHaveAttribute("aria-current", "true"));
    expect(rows[0]).not.toHaveAttribute("aria-current");

    await user.click(rows[1]!);
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/learning/minicodes/01MOCKBICEP?t=7"));
    expect(video.currentTime).toBe(7);
    expect(rows[1]).toHaveAttribute("aria-current", "true");
  });

  it("shows untimed transcripts as plain text without seek buttons", async () => {
    server.use(
      http.get(`${API}/minicodes/:id/transcript`, () =>
        HttpResponse.json({
          ...transcript,
          timed: false,
          source: "uploaded-text",
          segments: [{ start: 0, end: 0, startLabel: null, speaker: null, text: "Plain paragraph one." }],
        }),
      ),
    );
    renderSection("/learning/minicodes/01MOCKBICEP");
    const list = await screen.findByRole("list", { name: "Transcript" });
    expect(list).toHaveTextContent("Plain paragraph one.");
    expect(within(list).queryAllByRole("button")).toHaveLength(0);
    expect(screen.getByText(/no timestamps/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Follow along")).not.toBeInTheDocument();
  });

  it("falls back to the indexed sections when the transcript can't be loaded", async () => {
    server.use(http.get(`${API}/minicodes/:id/transcript`, () => HttpResponse.json({ error: "boom" }, { status: 500 })));
    renderSection("/learning/minicodes/01MOCKBICEP");
    const list = await screen.findByRole("list", { name: "Transcript" });
    await waitFor(() => expect(within(list).getAllByRole("button")).toHaveLength(2));
    expect(list).toHaveTextContent("Pushing to the registry");
  });

  it("embeds the Stream player with the start time", async () => {
    renderSection("/learning/minicodes/01MOCKBICEP?t=125");
    const frame = await screen.findByTitle("Video: Minicode: Bicep private registry");
    const src = new URL(frame.getAttribute("src")!);
    expect(JSON.parse(src.searchParams.get("embed")!)).toMatchObject({ st: 125, ust: true });
  });

  it("shows a not-found message for unknown ids", async () => {
    renderSection("/learning/minicodes/nope");
    expect(await screen.findByRole("alert")).toHaveTextContent("This minicode was not found.");
  });
});
