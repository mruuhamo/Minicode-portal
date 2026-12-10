// Captures docs/screenshots/{listing,search,detail,admin-list,admin-edit}.png from a running dev server
// (see docs/week4-frontend.md and docs/week5-process-pilot.md). The admin shot saves one title correction.
//   npx playwright install chromium   (once)
//   npm run screenshots               (APP_URL=http://localhost:5173 SEARCH_QUERY=bicep)
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "playwright";

const appUrl = (process.env.APP_URL ?? "http://localhost:5173").replace(/\/$/, "");
const query = process.env.SEARCH_QUERY ?? "bicep";
const outDir = resolve(process.env.OUT_DIR ?? resolve(import.meta.dirname, "../../docs/screenshots"));
await mkdir(outDir, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
const shot = async (name) => {
  await page.screenshot({ path: resolve(outDir, `${name}.png`), fullPage: true });
  console.log(`saved ${resolve(outDir, `${name}.png`)}`);
};

try {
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
} finally {
  await browser.close();
}
