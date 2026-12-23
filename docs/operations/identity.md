# Single Sign-On and Provisioning

## Sign-in (OpenID Connect)

Any OIDC provider works: Microsoft Entra ID, Okta, Ping, Keycloak, Google Workspace or Auth0.
Register the workspace as a **web application** (confidential client) with this redirect URI:

```
https://<PUBLIC_BASE_URL>/api/v1/auth/oidc/<provider name>/callback
```

Then declare the provider in the file `IDENTITY_CONFIG_FILE` points to (see
`infrastructure/config/identity.example.yaml`) and put the client secret in the environment
variable it names.

| Setting | Meaning |
|---|---|
| `PUBLIC_BASE_URL` | Where browsers reach the API; https in production |
| `WEB_BASE_URL` | Where the web app is served; https in production |
| `SSO_SESSION_HOURS` | Lifetime of the session a sign-in creates (default 12) |

What the platform checks on every sign-in:

- **Flow:** Authorization Code with PKCE (S256), a single-use state that expires after 10 minutes,
  and a nonce.
- **ID token:**
  - signature against the provider's published keys, refetched when keys rotate
  - only asymmetric algorithms
  - `iss` and `aud`, plus `azp` when there are several audiences
  - `exp`, `iat` and `nbf`, with 60 s of allowed clock skew
- **Email:** it must be verified (`email_verified: true`). `allowed_email_domains` can restrict
  which domains may sign in.
- **Accounts:** a user is identified by provider and subject. The first sign-in never takes over an
  existing account that has the same email, unless the provider sets `link_by_email: true`.
  `auto_provision: false` allows only users who were provisioned in advance.
- **Disabled users** are refused, and so are service accounts.
- **The session token** reaches the browser in the URL fragment, which is never sent to a server
  or written to logs. The page then removes it from the address bar. Signing out revokes the
  session on the server.
- **ID tokens and provider access tokens** are never stored.

## API tokens

People create their own tokens under **their name > API tokens**, for scripts and integrations.

| | |
|---|---|
| Access | *Read only*, or *Read and write* |
| Project | All of the person's projects, or one |
| Life | 90 days by default, `API_TOKEN_MAX_DAYS` (default 365) at most |
| Limit | 25 active tokens per person |

A token can never do more than its owner, and loses access when they do. No token can approve or reject,
manage members, accept a security risk, delete a project or create more tokens; those need a signed-in
session. Read-only tokens cannot ask TrustGraph questions either, because each one costs a model call.
Creating and revoking tokens is audited. Tokens are stored hashed and shown once.

For the first administrator, or when your identity provider is down, issue one on the server:

```bash
agentic-sdlc create-token ana@example.com --scope full --hours 2
```

`full` is equivalent to signing in, except where an approval needs a second factor. The command is audited.

## Multi-factor authentication for approvals

Your identity provider decides who needs a second factor to sign in. To also require a *recent* one to
approve, list the gates:

```bash
APPROVAL_MFA_GATES='["release_staging","release_production"]'   # also: architecture, implementation_scope
APPROVAL_MFA_MAX_AGE_MINUTES=60
```

Approvers whose second factor is missing or older than that are sent back to the identity provider, then
return to the approval. Rejecting never needs it. The time is recorded with the approval in the audit
trail. Single sign-on must be configured; without it, nobody can approve these gates.

The ID token must prove two things, and approval is refused if either is missing:

- **That a second factor was used:** an `amr` claim containing one of `mfa_amr_values` (default `mfa`), or
  an `acr` claim equal to one of `mfa_acr_values`. Set these per provider in the identity file.
- **When:** the `auth_time` claim. Some providers send it only if you add it to the ID token as an optional
  claim; check yours before you turn this on.

## SAML

ORQIVON speaks OpenID Connect, not SAML. If your identity provider only offers SAML, put a broker in between:

1. In [Keycloak](https://www.keycloak.org/), add your provider as a SAML v2.0 identity provider in a realm.
2. In that realm, create a confidential OpenID Connect client with ORQIVON's redirect URI (above).
3. Map the SAML attributes for email, name and groups to the `email`, `name` and `groups` claims.
4. Declare the realm as ORQIVON's provider: `issuer: https://<keycloak>/realms/<realm>`.

Email must arrive as verified: turn on **Trust Email** for the SAML provider only if it checks addresses.
For approvals that need MFA, the broker must also pass on `amr` or `acr`. This setup is not part of
ORQIVON's automated tests.

## Roles from directory groups

`group_roles` maps a group to `admin`, or to a project (by key) and a role. Roles granted this way
are **managed**: they are recomputed whenever the user's groups change. Removing someone from a
group removes the role. Roles a project owner grants by hand are never changed by the sync. Every
change is recorded as a `user.roles_synced` audit event.

Groups come from SCIM when the user is provisioned over SCIM. Otherwise they come from the ID
token's `groups_claim` at each sign-in.

## Provisioning (SCIM 2.0)

Endpoint: `https://<PUBLIC_BASE_URL>/scim/v2`. Authentication: a bearer token. Generate a long
random value, put it in `SCIM_BEARER_TOKEN` on the API, and give the same value to your IdP's
provisioning app. SCIM is off while that variable is unset.

| Supported | Notes |
|---|---|
| `Users`: list (filter `userName`, `externalId`, `emails.value` with `eq`), create, get, replace, patch, delete | Delete deactivates the user and keeps the account, so approvals and audit records keep their author |
| `Groups`: list (filter `displayName`, `externalId`), create, get, replace, patch (add, remove or replace members, rename), delete | Membership drives managed roles |
| `ServiceProviderConfig`, `ResourceTypes` | |
| Not supported | bulk, sort, ETags, password changes |

Deactivating a user (`active: false`, or DELETE) **revokes all of that user's sessions and tokens
immediately**.
