# Releases

ORQIVON follows [semantic versioning](https://semver.org). Each release publishes:

| What | Where |
|---|---|
| API image | `ghcr.io/joyrana/orqivon-api:<version>` and `:latest` |
| Worker image (API plus the sandbox test toolchain) | `ghcr.io/joyrana/orqivon-worker:<version>` and `:latest` |
| Web image | `ghcr.io/joyrana/orqivon-web:<version>` and `:latest` |
| Helm chart | `oci://ghcr.io/joyrana/charts/agentic-sdlc`, version `<version>` |
| Release notes | GitHub Releases, with the chart attached |

Images carry an SBOM and signed build provenance. Verify an image with:

```bash
gh attestation verify oci://ghcr.io/joyrana/orqivon-api:<version> --repo joyrana/ORQIVON
```

## Installing a release

```bash
helm install orqivon oci://ghcr.io/joyrana/charts/agentic-sdlc --version <version> -f my-values.yaml
```

See [Kubernetes](kubernetes.md) for the values to set.

## Cutting a release (maintainers)

1. Make sure `main` is green.
2. In a pull request, set the new version and move the `Unreleased` section of `CHANGELOG.md` under
   it with the date. `python3 scripts/release_check.py <version>` lists any file you missed. That
   changelog section becomes the release notes. Merge the pull request.
3. Tag `main` and push the tag:

   ```bash
   git tag -s v0.2.0 -m "ORQIVON 0.2.0" && git push origin v0.2.0
   ```

4. The **Release** workflow builds and pushes the images and the chart (versioned from the tag),
   attests the images and creates the GitHub release. Tags not on `main` are refused.

The first time packages are published, set them to public in the repository's package settings so
anyone can pull without signing in.
