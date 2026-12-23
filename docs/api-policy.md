# API versioning and deprecation

The REST API lives under `/api/v1`. Its contract is `services/api/openapi.json`, and CI fails when the code
and that file disagree.

**Until ORQIVON 1.0**, a minor release (0.x) may break the API. The changelog says so under "Changed" or
"Removed". Patch releases never do.

**From 1.0:**

- Within `/api/v1`, changes only add: new endpoints, optional parameters, response fields and enum values.
  Clients must ignore fields and values they don't know.
- Anything that would break a client goes into a new version, such as `/api/v2`. The old one keeps working
  for at least 12 months after that.
- A deprecated endpoint is marked `deprecated` in the OpenAPI document, listed in the changelog, and returns
  `Deprecation` and `Sunset` headers.
- A security problem can force a faster change. The advisory will say so.

Not covered: `/scim/v2` follows the SCIM standard, `/api/v1/metrics` names may change in minor releases, and
endpoints under `/api/v1/system` serve the web app.

There are no idempotency keys yet. If a create request times out, check whether it worked before you repeat
it.
