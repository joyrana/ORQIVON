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

ORQIVON can also be a SAML 2.0 service provider. Prefer OpenID Connect if your provider offers both. In the
file `IDENTITY_CONFIG_FILE` points to:

```yaml
saml_providers:
  - name: adfs
    display_name: Company sign-in
    idp_metadata_file: /etc/agentic-sdlc/idp.xml   # or idp_entity_id, idp_sso_url and idp_certificates
    email_attribute: email          # null if the NameID is the email address
    name_attribute: name
    groups_attribute: groups
    allowed_email_domains: [example.com]
```

Give your provider's administrator `https://<api>/api/v1/auth/saml/adfs/metadata`.

What the provider must send:

- a **signed assertion** (SHA-256 or better), for the audience in our metadata, answering our request;
- a **lasting NameID** (`persistent`, or an identifier that never changes), because people are recognised by it;
- the **email** as an attribute. SAML has no "verified" flag, so only connect providers you trust for the
  domains you list.

Sign-ins that start at the provider (its app tile) are refused; link the tile to
`https://<api>/api/v1/auth/saml/adfs/login` instead. `sp_certificate` and `sp_key_env` sign our requests and
decrypt encrypted assertions; `require_encryption` insists on them. For approvals that need MFA, list the
`AuthnContextClassRef` values that prove it in `mfa_contexts`. Single logout is not supported.

SAML is tested against a signing test provider, not yet against a real product. Try a sign-in before you
rely on it.

## Custom roles and approval rules

Built-in roles and approvals fit most teams. To change them, point `POLICY_FILE` (Helm: `config.policy`) at a
copy of [`policy.example.yaml`](../../infrastructure/config/policy.example.yaml):

- **`roles`** adds roles made of permissions. Everyone with a role can read the project. A role with
  `project.members.manage` can give itself any other, so treat it as an owner.
- **`approvals`** sets which roles decide a gate and how many different people must approve. One refusal
  settles it.

Restart the API and worker after a change. A request that is already open keeps the rules it was created
with. No policy file can let agents or API tokens approve, or let people approve their own revision.
**Administration → Roles and approvals** shows what is in force.

## Administration

Administrators have an **Administration** page (account menu): find people, deactivate them, make them
administrators, end their sessions and tokens, link a single sign-on account to an existing person, see
everyone's API tokens, and search the audit trail. Nobody can remove their own access, and accounts and
administrator rights that come from the directory are changed there.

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
