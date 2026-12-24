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

## Running without a shared disk

Several API and worker processes normally share one data directory. With files in S3 they don't have to: set
`DATA_DIR_SHARED=false` on all of them and give each its own directory, which may be temporary. In the Helm
chart, `persistence.enabled: false` does this for you.

Each server then keeps its own copies of repositories, and brings them up to date from your Git host when it
needs them. Work the agents have not pushed yet goes to S3 as small Git bundles, so another worker can carry on
if one stops. The built-in staging is put back from the release artifact.

Choose this before your first delivery. Changing over later does not move what is on the shared disk: finish or
cancel open deliveries first, and expect to register sample repositories again. Repositories on your Git host are
fetched afresh.

- The first use of a large repository on a new server waits for a clone. Keep the directories if you can.
- If a remote's history is rewritten during a run, the host must still hand out the old commit, or the run stops.
- The offline advisory mirror (`advisories.enabled` in the chart) still needs the shared volume.
- When a project is deleted, other servers remove their copies the next time they use a repository, at
  most hourly, or when they are replaced.

To switch an installation that has runs under way, let them finish first: branches made before the switch
are only on the old volume. Sample repositories registered before it have to be registered again.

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
- **Repository copies** on each server's data directory. Use encrypted disks. (Bundles in S3 are encrypted.)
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
