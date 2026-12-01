# Standard CAS 2.0/3.0 Identity Plugin Example (`examples/identity-plugin-cas`)

Reference FDE project demonstrating how to build a complete container image for CAS 2.0/3.0 redirect login and managed-subtree directory synchronization using `@ontomato/identity-plugin-sdk`, **without copying any platform SDK source code**.

> This directory is an example project and is **never** packaged into shipped Ontomato product images.

## Quick Build & Self-Test

```bash
# Option A: Install SDK from an npm package registry (e.g. GitHub Packages)
docker build \
  --build-arg NPM_REGISTRY_URL=https://npm.pkg.github.com/ \
  -t example-identity-plugin-cas:1.0.0 .

# Option B: Offline build with packed SDK tarball
# (from OntoPlato repo: pnpm --filter @ontomato/identity-plugin-sdk pack)
docker build \
  --build-arg SDK_TARBALL=./ontomato-identity-plugin-sdk-1.0.0.tgz \
  -t example-identity-plugin-cas:1.0.0 .
```

## Required Environment Variables

- `PLUGIN_ID` (default `example-cas`) — must match `id` in `backend_data/identity-plugins.yaml`
- `PLUGIN_SHARED_SECRET` (≥ 32 bytes) — must match `sharedSecret` in `backend_data/identity-plugins.yaml`
- `PLATFORM_INTERNAL_URL` (default `http://datarag:18087`)
- `CAS_SERVER_URL` — external CAS base URL (e.g. `https://cas.example.edu/cas`)
- `CAS_VALIDATE_PATH` (default `/serviceValidate`, set `/p3/serviceValidate` for CAS 3.0 attributes)
- `ENABLE_SAMPLE_DIRECTORY` (default `true`, set `false` for redirect-only mode)
