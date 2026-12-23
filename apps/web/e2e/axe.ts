import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/** No violations of WCAG 2.1 A and AA rules that axe can check automatically. */
export async function expectAccessible(page: Page, where: string): Promise<void> {
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => undefined); // event streams stay open
  await expect(page.getByRole("progressbar")).toHaveCount(0);
  // Fluent UI puts invisible focus sentinels in the page that hand focus on at once; axe cannot tell.
  const { violations } = await new AxeBuilder({ page })
    .exclude("[data-tabster-dummy]")
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const found = violations.map(
    (v) =>
      `${v.id} (${v.impact}): ${v.help}\n  ${v.nodes
        .slice(0, 5)
        .map((n) => `${n.html.slice(0, 200)} ${n.failureSummary?.slice(0, 300)}`)
        .join("\n  ")}`,
  );
  expect.soft(found, where).toEqual([]);
}

/** Fail on anything the content security policy blocked. */
export function watchPolicy(page: Page): () => void {
  const blocked: string[] = [];
  page.on("console", (m) => {
    if (/content security policy/i.test(m.text())) blocked.push(m.text());
  });
  return () => expect(blocked).toEqual([]);
}
