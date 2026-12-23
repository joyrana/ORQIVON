# Web application

React and Fluent UI, in `apps/web`. It talks only to the REST API, through a client generated from
`services/api/openapi.json`; the API makes every access decision, and the web app only hides what a person
cannot do.

## Languages

Text comes from `src/locales/en.ts` through `useI18n().t(key)`. A missing translation shows the English text,
so a language can be added screen by screen.

- **Translated so far:** navigation, account menu, sign-in, approvals and traceability. Other screens still
  have English text in the components; move it to the catalogue when you change them.
- **Hindi** is included to exercise the mechanism. It was drafted by machine and needs a native speaker's
  review.
- **To add a language:** copy the keys you want into `src/locales/<code>.ts` and register it in
  `src/i18n.tsx`. Right-to-left languages switch the layout direction.

The language follows the browser until someone picks one in the account menu. Dates and numbers follow the
browser's locale. Text the API writes (errors, reasons, generated documents) is English.

## Accessibility

See the [accessibility statement](../compliance/accessibility.md).
