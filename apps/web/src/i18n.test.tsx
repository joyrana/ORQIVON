import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider, LANGUAGES, translate, useI18n } from "./i18n";
import { en } from "./locales/en";

function Probe() {
  const { t, setLanguage } = useI18n();
  return <button onClick={() => setLanguage("hi")}>{t("nav.releases")}</button>;
}

it("switches language, remembers it and marks the page", () => {
  render(
    <I18nProvider>
      <Probe />
    </I18nProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Releases" }));
  expect(screen.getByRole("button", { name: "रिलीज़" })).toBeInTheDocument();
  expect(document.documentElement.lang).toBe("hi");
  expect(localStorage.getItem("asw.language")).toBe("hi");
});

it("falls back to English for text that is not translated", () => {
  expect(translate("hi", "trace.title")).toBe(en["trace.title"]);
  expect(translate("xx", "approvals.approve", { version: 3 })).toBe("Approve v3");
});

it("keeps every placeholder in translations", () => {
  const names = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort();
  for (const { messages } of Object.values(LANGUAGES))
    for (const [key, text] of Object.entries(messages))
      expect(names(text ?? ""), key).toEqual(names(en[key as keyof typeof en]));
});
