import { expect, test } from "@playwright/test";
import { expectAccessible, watchPolicy } from "./axe";

for (const scheme of ["light", "dark"] as const) {
  test(`sign-in, tokens and administration are accessible (${scheme})`, async ({ page }) => {
    const policyHeld = watchPolicy(page);
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Sign in to the workspace" })).toBeVisible();
    await expectAccessible(page, "sign-in");
    await page.getByLabel("Access token").fill("dev_admin");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(page.getByRole("button", { name: /Ada Admin/ })).toBeVisible();
    await expectAccessible(page, "projects");
    for (const path of ["/tokens", "/capabilities"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await expectAccessible(page, path);
    }
    await page.goto("/admin");
    for (const tab of ["People", "API tokens", "Audit trail", "Roles and approvals"]) {
      await page.getByRole("tab", { name: tab }).click();
      await expectAccessible(page, `administration: ${tab}`);
    }
    await page.getByRole("tab", { name: "People" }).click();
    await page
      .getByRole("button", { name: /^Manage / })
      .first()
      .click();
    await expect(page.getByRole("button", { name: "Close" })).toBeVisible();
    await expectAccessible(page, "administration: one person");
    policyHeld();
  });
}

test("the language can be changed from the account menu", async ({ page }) => {
  await page.addInitScript(() => sessionStorage.setItem("asw.token", "dev_owner"));
  await page.goto("/");
  await page.getByRole("banner").getByRole("button").click();
  await page.getByRole("menuitemradio", { name: "हिन्दी" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "hi");
  await page.reload();
  await expect(page.getByRole("link", { name: "क्षमताएँ" })).toBeVisible();
});
