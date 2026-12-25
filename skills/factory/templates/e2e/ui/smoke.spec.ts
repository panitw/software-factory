import { expect, test } from "../support/proof";

// A smoke test: the web UI is up and renders. Point it at a page anyone can open, such as "/login",
// and check something the page always shows, such as its title.
test("the web UI loads", async ({ page }) => {
  const response = await page.goto("/");
  expect(response?.status() ?? 0).toBeLessThan(500);
  await expect(page.locator("body")).toBeVisible();
});
