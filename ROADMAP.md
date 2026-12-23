# Roadmap

Where ORQIVON is going. Order shows priority, not dates; open an issue to argue for a change.

## Now: ready for a first pilot
- Measure two or three real models end to end and publish the results
- First tagged release (0.2.0) with public images and chart
- Run the TrustGraph integration against a live instance in CI
- Independent penetration test

## Next: ready to scale
- S3-compatible object storage, so no shared volume is needed
- Encryption of stored files with keys in your KMS
- Administration pages: users, roles, tokens and the workspace audit trail
- Load tests, published capacity figures and service-level targets
- Traceability view and domain packs in the web app

## Later
- Custom roles and approval rules as policy
- Native SAML (today: [through a broker](docs/operations/identity.md#saml))
- Idempotency keys and signed webhooks
- Accessibility checks against WCAG 2.1 AA, and translations
- Tamper-evident (hash-chained) audit trail

## Help wanted
Domain packs, SARIF analysers, language toolchains and documentation are good places to start. See
[CONTRIBUTING.md](CONTRIBUTING.md).
