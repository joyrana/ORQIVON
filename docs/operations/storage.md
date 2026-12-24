# File storage and encryption

Uploads and release artifacts are stored by the sha256 of their content. Every read checks that the content
still matches, so a damaged or altered file is refused.

## Where files go

By default they go to `objects/` in the data directory. To use S3 or a compatible store (MinIO, Ceph,
Cloudflare R2), set these on the API and the worker:

```bash
STORAGE_BACKEND=s3
STORAGE_S3_BUCKET=orqivon-files
STORAGE_S3_REGION=ap-south-1
# STORAGE_S3_PREFIX=orqivon                     # the default
# STORAGE_S3_ENDPOINT_URL=https://minio.example.com   # not needed for AWS
# STORAGE_S3_HTTP_HOSTS=["minio"]               # hosts allowed without TLS, e.g. inside the cluster
```

Credentials come from the usual AWS places: IRSA or pod identity on EKS, an instance profile, or
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. ORQIVON needs `s3:GetObject`, `s3:PutObject`,
`s3:DeleteObject` on `<bucket>/<prefix>/*` and `s3:ListBucket` on the bucket.

To move an existing installation, set the variables, restart, then run:

```bash
agentic-sdlc storage import-local     # copies; the old files stay until you delete them
```

**You still need the shared `/data` volume** when several pods run. Copies of repositories, with work that
has not been pushed yet, and local staging deployments live there.

`agentic-sdlc backup` does not include an S3 bucket. Turn on versioning, and replicate the bucket if you
need to survive the loss of a region.

## Encrypting files

With `STORAGE_ENCRYPTION` set, each file is encrypted with its own AES-256-GCM key before it is stored. That
key is wrapped by a master key:

| `STORAGE_ENCRYPTION` | Master key | Also set |
|---|---|---|
| `vault` | Vault's transit engine | `STORAGE_VAULT_URL`, `STORAGE_VAULT_KEY`, and the token in `VAULT_TOKEN` |
| `aws_kms` | AWS KMS | `STORAGE_KMS_KEY_ID`, `STORAGE_S3_REGION` |
| `local` | A variable from your secrets manager | `STORAGE_ENCRYPTION_KEYS=<name>:<key>`; make a key with `openssl rand -base64 32` |

With Vault and KMS the master key never reaches ORQIVON. Files stored before you turned encryption on stay
readable; encrypt them with `agentic-sdlc storage reencrypt`.

**If you lose the master key, the files are gone.** Back up a `local` key somewhere other than your ORQIVON
backups. With Vault, back up Vault.

What this does not cover:
- **The database.** It holds text extracted from documents. Use encrypted database storage.
- **Repository copies** on the data volume. Use an encrypted volume.
- **File names in storage** are hashes of the content, so someone who already has a file can tell whether it
  is stored.

If you only need encryption at rest from S3 itself, `STORAGE_S3_KMS_KEY_ID` asks S3 to encrypt with that KMS
key. S3 then decrypts for anyone allowed to read the bucket and use the key.

## Rotating the master key

- **`local`**: put the new key first and keep the old one, `2027:<new>,2026:<old>`. Restart, run
  `agentic-sdlc storage reencrypt`, then remove the old key.
- **`vault` and `aws_kms`**: rotate the key there. Old files stay readable with nothing to do in ORQIVON. If you
  switch to a different key, keep the old one usable and run `storage reencrypt`.

If you use several kinds in turn, first run `storage reencrypt` with `STORAGE_ENCRYPTION=none`.
