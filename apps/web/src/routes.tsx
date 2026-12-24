import type { MessageKey } from "./locales/en";

/** Project navigation, in lifecycle order. Only modules implemented against real APIs are listed. */
export const PROJECT_NAV: { path: string; label: MessageKey }[] = [
  { path: "", label: "nav.overview" },
  { path: "sources", label: "nav.sources" },
  { path: "requirements", label: "nav.requirements" },
  { path: "backlog", label: "nav.backlog" },
  { path: "activity", label: "nav.activity" },
  { path: "architecture", label: "nav.architecture" },
  { path: "approvals", label: "nav.approvals" },
  { path: "implementation", label: "nav.implementation" },
  { path: "quality", label: "nav.quality" },
  { path: "releases", label: "nav.releases" },
  { path: "traceability", label: "nav.traceability" },
  { path: "settings", label: "nav.settings" },
];
