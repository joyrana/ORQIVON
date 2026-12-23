# Changelog

Notable changes to ORQIVON. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Open-source project files: contributing guide with DCO sign-off, code of conduct, security
  policy, support, governance and trademark notes, issue and pull request templates, CODEOWNERS
  and Dependabot.
- Release workflow: tagging `vX.Y.Z` publishes signed container images and the Helm chart to GitHub
  Container Registry and creates a GitHub release.
- DCO check on pull requests.
- Security workflow: CodeQL, gitleaks over the full history, image vulnerability scans and OpenSSF
  Scorecard.

### Changed
- Every install path (CI, `setup.sh`, `make setup`, container images) installs exactly what
  `services/api/uv.lock` pins; image dependencies are hash-checked.
- The worker has its own image, `ghcr.io/joyrana/orqivon-worker`; the API image no longer carries
  pytest. Helm: set `image.worker` if you mirror images.
- The Helm chart now defaults to the published images (`ghcr.io/joyrana/orqivon-api` and
  `orqivon-web`).

## [0.1.0]

First public version: requirements intake from BRDs and transcripts, backlog, architecture,
model-backed coding in a sandbox, testing, verification, security gate, release gate and
deployment through your own pipeline, with human approvals throughout. See the README.
