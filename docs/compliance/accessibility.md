# Accessibility statement

**Target:** [WCAG 2.1](https://www.w3.org/TR/WCAG21/) level AA. **Status:** partly verified; no person who uses
assistive technology has tested ORQIVON yet, and there has been no independent audit.

## What is checked

The browser tests run [axe](https://github.com/dequelabs/axe-core) against the A and AA rules on every page of a
finished project, sign-in, tokens, capabilities and administration, in light and dark themes. A violation
fails the build. Automated rules find only part of the problems people meet.

Built in: keyboard operation, visible focus, a skip link, page titles, headings and landmarks, labels on every
field, status shown in words as well as colour, and lists beside every graph.

## Known limits

- Architecture diagrams are drawn by Mermaid and described only by a label. The same decisions are in the text
  of the proposal.
- Live updates change the page without being announced to screen readers.
- Not tested with real screen readers, voice control, or 400% zoom.

Found a barrier? [Open an issue](https://github.com/joyrana/ORQIVON/issues) and say what you were trying to do.
