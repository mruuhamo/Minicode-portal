import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import type { AdminPatch } from "../api/types";
import { admin, adminDetail, adminPage, bicep, searchPage } from "../test/fixtures";
import { renderSection } from "../test/render";
import { API, server } from "../test/server";

function asAdmin(seen: Request[] = []) {
  server.use(
    http.get(`${API}/me`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json(request.headers.get("x-dev-roles") === "none" ? { ...admin, roles: [], isAdmin: false } : admin);
    }),
    http.get(`${API}/manage/minicodes`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json(adminPage);
    }),
    http.get(`${API}/manage/minicodes/:id`, ({ request }) => {
      seen.push(request);
      return HttpResponse.json(adminDetail);
    }),
  );
  return seen;
}

describe("admin view", () => {
  it("is hidden from readers and the route explains the missing role", async () => {
    renderSection("/learning/admin");
    expect(await screen.findByRole("alert")).toHaveTextContent("needs the Learning.Admin role");
    expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();
  });

  it("lists the needs-review queue by default and keeps the view in the URL", async () => {
    const seen = asAdmin();
    const user = userEvent.setup();
    renderSection("/learning/admin");

    expect(await screen.findByRole("link", { name: "Admin" })).toBeInTheDocument();
    const link = await screen.findByRole("link", { name: bicep.title });
    expect(link).toHaveAttribute("href", "/learning/admin/minicodes/01MOCKBICEP");
    expect(screen.getByText("low confidence or invalid LLM output")).toBeInTheDocument();
    expect(screen.getByText("edited: title")).toBeInTheDocument();
    const review = screen.getByRole("button", { name: /^Needs review/ });
    expect(review).toHaveTextContent("Needs review (1)");
    expect(review).toHaveAttribute("aria-pressed", "true");
    const listCall = () => seen.filter((r) => new URL(r.url).pathname.endsWith("/manage/minicodes")).at(-1)!;
    expect(new URL(listCall().url).searchParams.get("needsReview")).toBe("true");

    await user.click(screen.getByRole("button", { name: /^All/ }));
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/learning/admin?view=all"));
    await waitFor(() => expect(new URL(listCall().url).searchParams.has("needsReview")).toBe(false));
  });

  it("has an expiring-soon view that asks the API for recordings close to Teams auto-expiry", async () => {
    const seen = asAdmin();
    server.use(
      http.get(`${API}/manage/minicodes`, ({ request }) => {
        seen.push(request);
        const expiring = new URL(request.url).searchParams.get("expiring") === "true";
        return HttpResponse.json({
          ...adminPage,
          counts: { ...adminPage.counts, expiring: 1, expiryWarningDays: 30 },
          items: expiring ? [{ ...adminPage.items[0], expiresAt: "2026-11-29T00:00:00Z", expiryStatus: "expiring", expiresInDays: 12 }] : adminPage.items,
        });
      }),
    );
    const user = userEvent.setup();
    renderSection("/learning/admin");

    const button = await screen.findByRole("button", { name: /^Expiring soon/ });
    await waitFor(() => expect(button).toHaveTextContent("Expiring soon (1)"));
    await user.click(button);
    await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/learning/admin?view=expiring"));
    expect(await screen.findByText("Expires in 12 days")).toBeInTheDocument();
    const last = seen.filter((r) => new URL(r.url).pathname.endsWith("/manage/minicodes")).at(-1)!;
    expect(new URL(last.url).searchParams.get("expiring")).toBe("true");
    expect(new URL(last.url).searchParams.has("needsReview")).toBe(false);
  });
  it("saves only changed fields, constrained to the taxonomy, and shows AI values and history", async () => {
    asAdmin();
    const patches: AdminPatch[] = [];
    server.use(
      http.patch(`${API}/manage/minicodes/:id`, async ({ request }) => {
        const patch = (await request.json()) as AdminPatch;
        patches.push(patch);
        return HttpResponse.json({
          ...adminDetail,
          ...patch,
          overriddenFields: ["title", ...Object.keys(patch)],
          audit: [...adminDetail.audit, { id: "a2", recordingId: bicep.id, at: "2026-11-05T10:00:00+00:00", user: "dev", changes: { topics: { from: bicep.topics, to: patch.topics } } }],
        });
      }),
    );
    const user = userEvent.setup();
    renderSection("/learning/admin/minicodes/01MOCKBICEP");

    const topics = within(await screen.findByRole("group", { name: "Topics" }));
    expect(screen.getByText("Bicep modules in a private registry")).toHaveClass("mcl-field__ai");
    expect(screen.getByRole("button", { name: "Revert title to AI value" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "admin@contoso.com" })).toBeInTheDocument();
    // only taxonomy topics are offered
    expect(topics.getAllByRole("checkbox")).toHaveLength(3);

    await user.click(topics.getByRole("checkbox", { name: "AI & Generative AI" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ topics: ["devops-iac", "azure-platform", "ai-genai"] });
    expect(await screen.findByText("Saved: topics.")).toHaveAttribute("role", "status");
    expect(await screen.findByRole("cell", { name: "dev" })).toBeInTheDocument();
  });

  it("reverts an override with null and rejects an empty title", async () => {
    asAdmin();
    const patches: AdminPatch[] = [];
    server.use(
      http.patch(`${API}/manage/minicodes/:id`, async ({ request }) => {
        patches.push((await request.json()) as AdminPatch);
        return HttpResponse.json({ ...adminDetail, title: "Bicep modules in a private registry", overriddenFields: [], overrides: {} });
      }),
    );
    const user = userEvent.setup();
    renderSection("/learning/admin/minicodes/01MOCKBICEP");

    await user.clear(await screen.findByRole("textbox", { name: "Title" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Title can't be empty");
    expect(patches).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Revert title to AI value" }));
    await waitFor(() => expect(patches).toEqual([{ title: null }]));
    expect(await screen.findByRole("textbox", { name: "Title" })).toHaveValue("Bicep modules in a private registry");
  });

  it("edits key takeaways one per line", async () => {
    asAdmin();
    const patches: AdminPatch[] = [];
    server.use(
      http.patch(`${API}/manage/minicodes/:id`, async ({ request }) => {
        const patch = (await request.json()) as AdminPatch;
        patches.push(patch);
        return HttpResponse.json({ ...adminDetail, ...patch, overriddenFields: ["title", "takeaways"] });
      }),
    );
    const user = userEvent.setup();
    renderSection("/learning/admin/minicodes/01MOCKBICEP");

    const box = await screen.findByRole("textbox", { name: "Key takeaways (one per line)" });
    expect(box).toHaveValue("Version modules with semantic tags.\nPipelines pull modules from ACR with OIDC.");
    await user.clear(box);
    await user.type(box, "First point.{enter}{enter}  Second point.  ");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(patches).toEqual([{ takeaways: ["First point.", "Second point."] }]));
    expect(await screen.findByRole("button", { name: "Revert key takeaways to AI value" })).toBeInTheDocument();
  });

  it("re-enriches the recording with force and reloads it", async () => {
    const seen = asAdmin();
    let body: unknown;
    server.use(
      http.post(`${API}/manage/enrich`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ enrichment: {}, index: { recordings: 1 } });
      }),
    );
    const user = userEvent.setup();
    renderSection("/learning/admin/minicodes/01MOCKBICEP");

    await user.click(await screen.findByRole("button", { name: "Re-enrich with AI" }));
    expect(await screen.findByText(/Re-enriched with the AI model/)).toBeInTheDocument();
    expect(body).toEqual({ ids: ["01MOCKBICEP"], force: true });
    await waitFor(() => expect(seen.filter((r) => new URL(r.url).pathname.endsWith("/01MOCKBICEP"))).toHaveLength(2));
  });

  it("dev role switch sends X-Dev-Roles and hides the admin link for readers", async () => {
    sessionStorage.clear();
    const seen = asAdmin();
    const user = userEvent.setup();
    renderSection("/learning", { devRoleToggle: true });

    expect(await screen.findByRole("link", { name: "Admin" })).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "Development role" }), "reader");

    await waitFor(() => expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument());
    expect(seen.at(-1)!.headers.get("x-dev-roles")).toBe("none");
    expect(sessionStorage.getItem("mcl-dev-role")).toBe("reader");
  });
});

describe("pilot hooks", () => {
  it("shows the feedback link and reports clicks without user identifiers", async () => {
    const onTelemetry = vi.fn();
    renderSection("/learning", { feedbackUrl: "https://forms.office.com/r/pilot", onTelemetry });

    const link = await screen.findByRole("link", { name: /Give feedback/ });
    expect(link).toHaveAttribute("href", "https://forms.office.com/r/pilot");
    expect(link).toHaveAttribute("target", "_blank");
    link.addEventListener("click", (e) => e.preventDefault());
    await userEvent.setup().click(link);
    expect(onTelemetry).toHaveBeenCalledWith({ name: "feedback_click", properties: { page: "listing" } });
  });

  it("reports searches, zero-result queries and hit clicks", async () => {
    const onTelemetry = vi.fn();
    const user = userEvent.setup();
    renderSection("/learning?q=registry", { onTelemetry });

    await user.click(await screen.findByRole("link", { name: /Play from 02:05/ }));
    expect(onTelemetry).toHaveBeenCalledWith({ name: "search", properties: { queryLength: 8, resultCount: 1, filterCount: 0 } });
    expect(onTelemetry).toHaveBeenCalledWith({ name: "hit_click", properties: { minicodeId: "01MOCKBICEP", rank: 1, start: 125 } });
    await waitFor(() =>
      expect(onTelemetry).toHaveBeenCalledWith({ name: "minicode_open", properties: { minicodeId: "01MOCKBICEP", start: 125 } }),
    );

    server.use(http.get(`${API}/search`, () => HttpResponse.json({ ...searchPage, items: [], count: 0, query: "kubernetes" })));
    onTelemetry.mockClear();
    renderSection("/learning?q=kubernetes&tags=ai-genai", { onTelemetry });
    await waitFor(() =>
      expect(onTelemetry).toHaveBeenCalledWith({ name: "search_no_results", properties: { queryText: "kubernetes", filterCount: 1 } }),
    );
    expect(JSON.stringify(onTelemetry.mock.calls)).not.toMatch(/dev\.user|@/);
  });

  it("a throwing telemetry handler does not break the page", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    renderSection("/learning?q=registry", {
      onTelemetry: () => {
        throw new Error("boom");
      },
    });
    expect(await screen.findByRole("heading", { name: '1 minicode for "registry"' })).toBeInTheDocument();
  });
});
