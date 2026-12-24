# Governance

## Roles

- **Users** run ORQIVON and help by reporting issues and sharing feedback.
- **Contributors** submit changes. Anyone can become a contributor.
- **Maintainers** review and merge changes, triage issues, cut releases and steward the roadmap.
  They are listed in [MAINTAINERS.md](MAINTAINERS.md).

## Decisions

Day-to-day decisions happen in issues and pull requests. Significant technical decisions are
proposed and recorded as [architecture decision records](docs/decisions). Maintainers aim for
consensus; when it cannot be reached, the maintainers decide.

## Becoming a maintainer

Anyone who has had about five substantial pull requests merged, or has reviewed or triaged helpfully for a
couple of months, can ask or be nominated in an issue. Existing maintainers decide by consensus within two
weeks and give reasons either way. A maintainer can look after one area only.

## If the maintainers disappear

The licence lets anyone fork and continue. If no maintainer has replied anywhere for three months,
contributors are welcome to do so under a new name (see [TRADEMARKS.md](TRADEMARKS.md)).

## Openness

ORQIVON has one edition, all of it open source, and no contributor licence agreement
([ADR-0009](docs/decisions/0009-fully-open-source.md)). Changing that needs a new ADR, discussed in public.

## Releases

Releases follow [semantic versioning](https://semver.org). Tagging `vX.Y.Z` on `main` publishes
container images and the Helm chart (see [docs/operations/releases.md](docs/operations/releases.md)).
Changes are summarised in [CHANGELOG.md](CHANGELOG.md).
