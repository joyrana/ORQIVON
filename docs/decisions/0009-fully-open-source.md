# ADR-0009: One fully open-source edition

- Status: Accepted
- Date: 2026-12-24

## Context

ORQIVON started with a proprietary licence and offline licence keys, meant for a commercial product. Both
were removed when it moved to Apache-2.0, but nothing said whether some features might later be held back
for a paid edition. People deciding whether to adopt or contribute need to know.

## Decision

- There is one edition. Every feature, including single sign-on, audit export, encryption and custom roles,
  is in this repository under Apache-2.0.
- No licence keys, feature gates or paid tiers in the code, and nothing is reported to the project: no
  telemetry, no update check.
- Contributors keep their copyright and sign off with the DCO. There is no contributor licence agreement, so
  no one, the maintainer included, can relicense other people's contributions without asking them.
- Support is by the community, best effort. Anyone may sell support, hosting or changes built on ORQIVON, as
  the licence allows; [TRADEMARKS.md](../../TRADEMARKS.md) covers the name.

## Consequences

- Certifications such as SOC 2 and ISO 27001 cover an organisation that runs a service. The project runs
  none, so it does not seek them. It keeps the [compliance pack](../compliance/README.md) for organisations
  that run ORQIVON and need evidence for their own audits.
- There is no revenue to pay for a penetration test or an accessibility audit. Both depend on a sponsor, a
  volunteer or an adopter who shares their report.
- There are no response-time guarantees. Organisations that need them must staff or buy them elsewhere.
