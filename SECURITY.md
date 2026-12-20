# Security policy

ORQIVON runs model-generated code, holds repository credentials and handles customer documents,
so we take security reports seriously and thank everyone who reports responsibly.

## Supported versions

Security fixes go into the latest release and `main`. Upgrade to the newest release to receive
them.

## Reporting a vulnerability

**Do not open a public issue.** Report privately through GitHub:
[Security → Report a vulnerability](https://github.com/joyrana/ORQIVON/security/advisories/new).
If that is not available to you, email **joyrana.dev@gmail.com** with "ORQIVON security" in the
subject.

Please include the affected version or commit, the impact, steps to reproduce and any proof of
concept. We aim to acknowledge reports within 3 working days, agree a fix and disclosure date
with you, and credit you in the advisory unless you prefer otherwise.

## Scope

In scope: the API, worker, skills runtime, sandbox, web app, Helm chart and container images in
this repository. Out of scope: third-party services and models you connect, and findings that
need an already-compromised administrator account.

The design assumptions are in the [threat model](docs/security/threat-model.md).
