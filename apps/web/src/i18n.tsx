import { createContext, useContext, useLayoutEffect, useMemo, useState, type ReactNode } from "react";
import { en, type MessageKey } from "./locales/en";
import { hi } from "./locales/hi";

/**
 * A small message catalogue. English is complete by definition; a missing translation shows the English
 * text, so a language can be added screen by screen. See docs/architecture/web-app.md.
 */
export const LANGUAGES: Record<string, { label: string; messages: Partial<Record<MessageKey, string>> }> = {
  en: { label: "English", messages: en },
  hi: { label: "हिन्दी", messages: hi },
};
const RTL = new Set(["ar", "fa", "he", "ur"]);
const KEY = "asw.language";

type Values = Record<string, string | number>;
type I18n = {
  language: string;
  dir: "ltr" | "rtl";
  setLanguage: (code: string) => void;
  t: (key: MessageKey, values?: Values) => string;
};

export function translate(language: string, key: MessageKey, values: Values = {}): string {
  const text = LANGUAGES[language]?.messages[key] ?? en[key];
  return text.replace(/\{(\w+)\}/g, (whole, name: string) => String(values[name] ?? whole));
}

/** The saved choice, else the first browser language we have, else English. */
export function initialLanguage(): string {
  try {
    const saved = localStorage.getItem(KEY);
    if (saved && saved in LANGUAGES) return saved;
  } catch {
    /* storage unavailable */
  }
  const wanted = (navigator.languages ?? []).map((l) => l.split("-")[0] ?? "");
  return wanted.find((l) => l in LANGUAGES) ?? "en";
}

const Context = createContext<I18n>({
  language: "en",
  dir: "ltr",
  setLanguage: () => undefined,
  t: (key, values) => translate("en", key, values),
});

export function I18nProvider({ children }: { children: ReactNode }) {
  const [language, setCode] = useState(initialLanguage);
  const value = useMemo<I18n>(() => {
    const dir = RTL.has(language) ? "rtl" : "ltr";
    return {
      language,
      dir,
      setLanguage: (code) => {
        try {
          localStorage.setItem(KEY, code);
        } catch {
          /* only for this page load */
        }
        setCode(code);
      },
      t: (key, values) => translate(language, key, values),
    };
  }, [language]);
  useLayoutEffect(() => {
    document.documentElement.lang = language;
    document.documentElement.dir = value.dir;
  }, [language, value.dir]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export const useI18n = () => useContext(Context);
