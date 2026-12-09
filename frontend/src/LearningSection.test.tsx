import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LearningSection } from "./LearningSection";
import { demoVideoFor } from "./player/demoVideo";
import { API, requests } from "./test/server";

describe("demoVideoFor", () => {
  it("substitutes the minicode id, or keeps one shared demo video", () => {
    expect(demoVideoFor("/local-media/{id}.mp4", "a b/c")).toBe("/local-media/a%20b%2Fc.mp4");
    expect(demoVideoFor("/demo/minicode-demo.mp4", "x")).toBe("/demo/minicode-demo.mp4");
  });
});

describe("LearningSection", () => {
  it("owns a BrowserRouter when the host has none, and uses the host's token provider", async () => {
    window.history.pushState({}, "", "/learning/minicodes/01MOCKBICEP");
    render(<LearningSection apiBaseUrl={API} basePath="/learning/" getAccessToken={async () => "portal-token"} />);

    expect(await screen.findByRole("heading", { level: 1, name: "Minicode: Bicep private registry" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "← All minicodes" })).toHaveAttribute("href", "/learning");
    expect(requests.every((r) => r.headers.get("authorization") === "Bearer portal-token")).toBe(true);
    window.history.pushState({}, "", "/");
  });
});
