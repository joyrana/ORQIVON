# Control mapping

How ORQIVON's features support controls in SOC 2 (2017 Trust Services Criteria) and ISO/IEC 27001:2022
Annex A. **Supporting a control is not meeting it**: an auditor assesses how you configure, operate and
evidence it. Confirm the mapping with yours.

| ORQIVON feature | SOC 2 | ISO 27001 | You still need to |
|---|---|---|---|
| Single sign-on; passwords never stored | CC6.1 | 5.17, 8.5 | Enforce MFA at your identity provider |
| SCIM provisioning; deactivation revokes access at once | CC6.2 | 5.16, 5.18 | Review access regularly |
| Six project roles, denied by default; limited API tokens | CC6.3 | 5.15, 8.2, 8.3 | Decide who holds which role |
| Authors cannot approve their own architecture or scope; agents cannot approve anything | CC6.3, CC8.1 | 5.3 | Give release approval to someone outside the delivery team |
| Approvals bound to the exact content, with optional recent MFA | CC8.1 | 8.32 | Choose the gates that need MFA |
| Tests, security scan and your CI must pass before release | CC8.1 | 8.25, 8.28, 8.29 | Keep branch protection on in your Git host |
| Append-only audit trail with hash-chained seals, exportable | CC7.2 | 8.15 | Send it to your SIEM and alert on it |
| Metrics, traces, example alerts and dashboard | CC7.2 | 8.16 | Watch them, and run an incident process (CC7.4) |
| Sandbox without network for generated code | CC6.8 | 8.22, 8.31 | Consider gVisor on shared nodes |
| Dependency, code, secret and image scanning of ORQIVON itself | CC7.1 | 8.8 | Update promptly |
| Signed images, provenance and pinned dependencies | CC8.1 | 5.21 | Verify them before you deploy |
| Retention, deletion and erasure | C1.2 | 8.10 | Set retention periods; expire backups |
| Checksummed backup and restore | A1.2 | 8.13 | Copy backups off the cluster; rehearse a restore |
| Encryption of stored files with keys in your KMS | CC6.1 | 8.24 | Turn it on, and look after the keys |
| HTTPS required in production | CC6.7 | 8.24 | Encrypt volumes and the database at rest |

Not covered by any feature: security training, supplier management, risk assessment, business continuity
planning, physical security and HR controls.
