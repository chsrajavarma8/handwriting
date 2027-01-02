import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const sheet = path.join(here, "..", "test-results", "e2e-work", "sheet.png");

test("create a style, upload a sheet, preview a page and export a PDF", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Handwriting Notes" })).toBeVisible();
  await page.getByRole("button", { name: "Choose handwriting" }).click();
  await expect(page.getByText("No handwriting styles yet")).toBeVisible(); // clean data folder

  // 1. Create a style (keyboard only).
  await page.getByLabel("New style name").fill("E2E hand");
  await page.getByLabel("New style name").press("Enter");
  await expect(page.getByRole("heading", { name: "E2E hand" })).toBeVisible();

  // 2. Upload the synthetic sheet and wait for processing.
  await page.getByTestId("sheet-file").setInputFiles(sheet);
  await expect(page.getByAltText("Preview of sheet.png")).toBeVisible();
  await page.getByRole("button", { name: "Add this sheet" }).click();
  await expect(page.getByText("186 character samples added from 1 file(s).")).toBeVisible();
  await expect(page.getByText("62 characters, 186 samples.")).toBeVisible();
  await expect(page.getByLabel("a: 3 samples", { exact: true })).toBeVisible();
  await expect(page.getByLabel("capital A: 3 samples", { exact: true })).toBeVisible();

  // Detected boxes (sheet.debug_image) load as a real image.
  await page.getByRole("button", { name: "Show detected boxes" }).click();
  const boxes = page.getByAltText(/box around each detected character/);
  await expect(boxes).toBeVisible();
  await expect.poll(() => boxes.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(100);

  // 3. Write text; missing characters are listed before rendering.
  await page.getByRole("link", { name: "Write & export" }).click();
  await page.getByLabel("Text to write").fill("# Test notes\n\nHello World 2026. The quick brown fox!\n- one\n- two");
  await expect(page.getByText(/no handwriting sample/)).toBeVisible();
  await expect(page.locator(".missing-list")).toContainText("!");

  // 4. Preview.
  await page.getByRole("button", { name: "Preview first page" }).click();
  const preview = page.getByAltText("Preview of page 1");
  await expect(preview).toBeVisible();
  await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(1240);
  await expect(page.getByText("Page 1 of 1")).toBeVisible();

  // 5. Export a PDF and download it.
  await page.getByLabel("File name").fill("e2e-notes.pdf");
  await page.getByRole("button", { name: "Make PDF" }).click();
  const link = page.getByRole("link", { name: "Download e2e-notes.pdf" });
  await expect(link).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
  expect(download.suggestedFilename()).toBe("e2e-notes.pdf");
  const file = await download.path();
  const bytes = readFileSync(file!);
  expect(bytes.subarray(0, 5).toString()).toBe("%PDF-");
  expect(bytes.length).toBeGreaterThan(50_000);
});

test("learn letters from a written page and its transcript", async ({ page }) => {
  const work = path.join(here, "..", "test-results", "e2e-work");
  await page.goto("/#/handwriting");
  await page.getByLabel("New style name").fill("Learned hand");
  await page.getByLabel("New style name").press("Enter");
  await expect(page.getByRole("heading", { name: "Learned hand" })).toBeVisible();

  await page.getByLabel("Page picture or PDF").setInputFiles(path.join(work, "notes-page.png"));
  await page.getByLabel("What the page says").fill(readFileSync(path.join(work, "notes-page.txt"), "utf8"));
  await page.getByRole("button", { name: "Learn from this page" }).click();
  await expect(page.getByText(/^Learned \d+ character samples from 1 page\(s\)\.$/)).toBeVisible({ timeout: 60_000 });

  // The alignment picture loads, and the page is listed as a source.
  await page.getByText("Show what was found").click();
  const pic = page.getByAltText(/with a box around each character found/);
  await expect.poll(() => pic.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(100);
  await expect(page.locator(".sources")).toContainText("notes-page.png");
  await expect(page.getByLabel("o: missing", { exact: true })).toHaveCount(0);

  // Remove what was learned again.
  await page.getByRole("button", { name: /Remove everything learned from pages/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove" }).click();
  await expect(page.getByRole("button", { name: /Remove everything learned from pages/ })).toHaveCount(0);
});

for (const width of [1024, 390]) {
  test(`works at ${width} px wide without horizontal scrolling`, async ({ page }) => {
    await page.setViewportSize({ width, height: 768 });
    for (const p of ["home", "handwriting", "write"]) {
      await page.goto(`/#/${p}`);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow).toBeLessThanOrEqual(0);
    }
  });
}

test("rejects requests from another website", async ({ request }) => {
  const r = await request.post("/api/styles", { data: { name: "x" }, headers: { Origin: "http://evil.example" } });
  expect(r.status()).toBe(403);
  expect((await r.json()).error.code).toBe("bad_origin");
});
