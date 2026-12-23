# Data processing agreement: template

**A starting point for your lawyer, not legal advice.** It is needed only if one company runs ORQIVON for
another, such as a hosted service. If you run ORQIVON yourself, you are the controller, no data reaches the
ORQIVON project, and there is nothing to sign with it. Text in [brackets] is for you to fill in.

---

**Between** [customer] (the controller) **and** [provider] (the processor), from [date], as part of
[main agreement].

**1. Subject and duration.** The processor runs ORQIVON for the controller for as long as the main agreement
lasts.

**2. Processing.** Set out in Annex 1. The processor acts only on the controller's documented instructions,
including on transfers to other countries, and says so if it believes an instruction breaks the law.

**3. Confidentiality.** Everyone with access is bound to confidentiality.

**4. Security.** The processor applies the measures in Annex 2 and does not lower the level of protection.

**5. Sub-processors.** Those in Annex 3 are approved. The processor gives [30] days' notice before adding or
replacing one, the controller may object, and the same duties are passed on in writing. The processor remains
liable for them.

**6. Requests from people.** The processor helps the controller answer them, with the export and erasure
functions of ORQIVON, within [10] days.

**7. Breaches.** The processor tells the controller without undue delay, and within [48] hours of becoming
aware, what happened, whose data is affected, the likely consequences and what is being done.

**8. Assessments.** The processor helps with data protection impact assessments and consultations with
authorities.

**9. End.** The processor returns or deletes the data within [30] days, as the controller chooses, and deletes
backups within [90] days, unless the law requires them to be kept.

**10. Evidence.** The processor provides what is needed to show compliance and allows audits with [30] days'
notice, no more than once a year unless there was a breach.

**11. Transfers.** Outside [EEA / UK / India], only under [standard contractual clauses / other mechanism].

## Annex 1: the processing

| | |
|---|---|
| Purpose | Planning, building, testing and releasing the controller's software |
| People | The controller's staff and contractors who use ORQIVON; people named in uploaded documents |
| Data | Name, work email, roles, sign-in times, decisions and comments; whatever uploaded documents contain |
| Special categories | None intended. The controller does not upload them |
| Kept for | See [data retention](../operations/data-lifecycle.md); audit events are kept for as long as the installation |

## Annex 2: security measures

Take these from the [control mapping](control-mapping.md) and the [threat model](../security/threat-model.md),
and keep only what your installation has switched on: single sign-on and MFA, roles, encryption in transit and
of stored files, isolation of generated code, audit trail, backups and restore drills, vulnerability scanning.

## Annex 3: sub-processors

| Company | Does | Where |
|---|---|---|
| [hosting provider] | Runs the servers, database and storage | [region] |
| [model provider, if any] | Receives document text and code to answer agents' requests | [region] |
