# Contributing to OntoPlato

Thank you for helping improve OntoPlato. Bug reports with clear reproduction steps, documentation improvements, and well-scoped pull requests are all welcome.

## Before you start

- **Questions and ideas**: open a thread in [GitHub Discussions](https://github.com/ontomato-ai/OntoPlato/discussions).
- **Bugs**: open a [GitHub Issue](https://github.com/ontomato-ai/OntoPlato/issues) with the OntoPlato version or commit, reproduction steps, expected vs. actual behavior, and relevant logs.
- **Security vulnerabilities**: do **not** report them publicly; follow [SECURITY.md](SECURITY.md).
- **Larger changes** (a new feature, an interface contract change, or an ontology format change): start as a discussion or an issue so the design is aligned before writing code.

## Making a change

1. Fork the repository and branch from `develop` as `feature/<topic>` or `fix/<topic>`.
2. Set up local development per [`docs/en/deployment/build-and-release.md`](docs/en/deployment/build-and-release.md) and [`docs/en/deployment/development.md`](docs/en/deployment/development.md).
3. Keep one topic per pull request, and preserve existing behavior unless the change is explicitly about that behavior.
4. Run the checks covering the directories you changed from the repository root:

   ```bash
   pnpm install --frozen-lockfile
   pnpm lint
   pnpm typecheck
   pnpm test
   pnpm test:scripts
   ```

   Java tests that require a database, a model, or an external service should be run selectively for the classes you touched.
5. Update the public documentation in the same pull request when you change user-visible behavior. `docs/zh/` and `docs/en/` are the single source of the public documentation; change both languages together. In English text, use the names shown in the product's English interface.
6. Write commit messages (subjects and bodies) and new or changed source-code comments in English. Use `type: description` for commit subjects, for example `fix: keep relationship order when saving ontomap`.
7. Open a pull request against `develop` explaining what changed, why, and how you verified it. Wait for `Checks` and, when the pull request changes `docs/`, for `Documentation` to pass before merging.

`develop` is the daily development line; `release/<major>.<minor>` carries release-candidate stabilization and same-minor patch fixes (merged back into `develop` via merge commits, never squashed); `main` holds formal releases only and fast-forwards from `release/<major>.<minor>`. Pushing `v<major>.<minor>.<patch>-rc.<N>` on `release/*` publishes `<version>` and `rc` (without advancing `main` or `latest`); pushing `v<major>.<minor>.<patch>` on `main` publishes `<version>` and `latest`.

Do not commit real configuration, credentials, or private business data.

## Tests

A test is worth keeping when it fails because something broke, not because someone made an intended change. Before adding an assertion, name the mistake it catches and verify that someone could make that mistake without noticing.

Do not assert:

- the full list, order, or count of navigation entries, sidebar sections, settings tabs, menus, or other registries;
- user-facing copy, titles, and button labels, or an error message when a status or error code already distinguishes the cases;
- that a prompt, skill document, CSS file, script, or other source contains a verbatim line;
- a constant, default value, or example copied from the implementation;
- how many times or in what order an internal function is called, unless that is the contract (for example, no retry or read once);
- the full shape of a private intermediate object, a DOM snapshot, or a third-party library's own text and class names.

When an intended change causes an existing test to fail only because the test pinned the thing you meant to change, update or narrow that assertion instead of blindly copying the new value into it.

## License and Contributor Terms

By submitting a contribution to OntoPlato, you agree that your contribution is licensed under the OntoPlato Open Source License in [`LICENSE`](LICENSE), including Section 2 (which permits the producer to adjust the open-source license terms and to use contributed code for commercial purposes, including cloud business operations).
