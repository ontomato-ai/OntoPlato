# Build and release

Read this page to build locally from source, confirm how the two repositories are paired, or find public images and release artifacts.

## Pairing the source trees

OntoPlato depends on the source of the public Ontomato repository in an adjacent directory. When checking out the code, place the two repositories under the same parent directory so that OntoPlato can reach the public repository through `../ontomato`.

To keep frontend and backend contracts and skill versions consistent, switch `../ontomato` to the commit specified by the current release line's [public source pin](../../../scripts/ci-public-pin) before building. For the shared foundation's directory structure and local build tools, see the [Ontomato development documentation](https://github.com/ontomato-ai/Ontomato/blob/develop/docs/development.md).

If you do not need to compile the source yourself and only want to deploy an instance from a ready-made installation package, see [Install](install.md) instead.

<!-- Draft: fill in source build entry points, GitHub Actions workflows, GHCR packages, and release artifact links once the public pipeline passes. -->
