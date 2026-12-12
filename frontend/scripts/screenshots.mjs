// Captures docs/screenshots/{listing,search,detail,admin-list,admin-edit,upload}.png from a running dev server
// (see docs/week4-frontend.md and docs/week5-process-pilot.md). The admin shot saves one title correction.
//   npx playwright install chromium   (once)
//   npm run screenshots               (APP_URL=http://localhost:5173 SEARCH_QUERY=bicep)
// ONLY=upload captures just the upload page; UPLOAD_VIDEO=<path to a short .mp4> adds a video to it.
// The upload shot fills the form but presses Cancel, so no minicode is created.
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "playwright";

const appUrl = (process.env.APP_URL ?? "http://localhost:5173").replace(/\/$/, "");
const query = process.env.SEARCH_QUERY ?? "bicep";
const only = process.env.ONLY ? process.env.ONLY.split(",") : null;
const want = (name) => !only || only.includes(name);
const outDir = resolve(process.env.OUT_DIR ?? resolve(import.meta.dirname, "../../docs/screenshots"));
await mkdir(outDir, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
const shot = async (name) => {
  await page.screenshot({ path: resolve(outDir, `${name}.png`), fullPage: true });
  console.log(`saved ${resolve(outDir, `${name}.png`)}`);
};

try {
  if (want("listing")) {
  await page.goto(`${appUrl}/`);
  await page.locator(".mcl-card").first().waitFor();
  await page.locator(".mcl-facet").first().waitFor();
  await shot("listing");

  await page.getByRole("searchbox", { name: "Search minicodes" }).fill(query);
  await page.getByRole("button", { name: "Search" }).click();
  await page.locator(".mcl-hit").first().waitFor();
  await shot("search");

  await page.locator(".mcl-hit").first().click();
  await page.getByRole("heading", { level: 1 }).waitFor();
  const video = page.locator("video");
  if (await video.count()) {
    // wait until the player has seeked to ?t= so the frame shows the jump target
    await page.waitForFunction(() => {
      const v = document.querySelector("video");
      return v && v.readyState >= 2 && !v.seeking && v.currentTime > 0;
    });
    await video.evaluate((v) => v.pause());
  }
  await page.waitForTimeout(300);
  await shot("detail");
  console.log(`detail URL: ${page.url()}`);

  // admin view (week 5): the local API runs with AUTH_MODE=dev, whose default dev user has Learning.Admin
  await page.goto(`${appUrl}/admin?view=all`);
  await page.locator(".mcl-table tbody tr").first().waitFor();
  await shot("admin-list");

  await page.locator(".mcl-table tbody tr th a").first().click();
  const title = page.getByRole("textbox", { name: "Title" });
  await title.waitFor();
  // make one correction so the edited badge and change history show up
  await title.fill(`${await title.inputValue()} (corrected)`);
  await page.getByRole("button", { name: "Save changes" }).click();
  await page.getByText(/^Saved:/).waitFor();
  await page.getByRole("button", { name: /Revert title to AI value/ }).waitFor();
  await shot("admin-edit");
  }

  if (want("upload")) {
    await page.goto(`${appUrl}/upload`);
    await page.getByRole("heading", { level: 1, name: "Upload a minicode" }).waitFor();
    if (process.env.UPLOAD_VIDEO) {
      await page.getByLabel("Video file").setInputFiles(process.env.UPLOAD_VIDEO);
      await page.getByText(/^Uploaded /).waitFor({ timeout: 60_000 });
    }
    const vtt =
      "WEBVTT\n\n00:00:05.000 --> 00:00:12.000\n<v Dev User>Welcome to this upload demo about Bicep parameter files.\n\n" +
      "00:00:25.000 --> 00:00:34.000\n<v Dev User>Next we validate the deployment with what-if before a production release.\n";
    await page.getByLabel("Transcript file").setInputFiles({ name: "demo.vtt", mimeType: "text/vtt", buffer: Buffer.from(vtt) });
    await page.locator(".mcl-upload__transcript").waitFor();
    await page.getByRole("button", { name: "Let AI create summary and takeaways" }).click();
    await page.getByText(/^AI summary and key takeaways added/).waitFor();
    await page.getByLabel("Title").fill("Minicode: Validate Bicep deployments with what-if");
    await page.getByLabel("Presenter").fill("Dev User");
    await page.getByLabel("Recording date").fill("2026-12-02");
    await page.getByRole("checkbox", { name: /DevOps/ }).first().check();
    await page.evaluate(() => document.querySelector("video")?.pause());
    await page.waitForTimeout(300);
    await shot("upload");
    await page.getByRole("button", { name: "Cancel" }).click();
    await page.waitForURL(`${appUrl}/`);
  }
} finally {
  await browser.close();
}
