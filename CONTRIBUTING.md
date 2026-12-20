# Contributing to OntoPlato

Thank you for helping improve OntoPlato. Bug reports with clear reproduction steps, documentation improvements, and well-scoped pull requests are all welcome.

[Get help](SUPPORT.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [中文参与指引](#中文参与指引)

## Before you start

- **Questions, bugs, and feature requests**: [open a GitHub issue](https://github.com/ontomato-ai/OntoPlato/issues/new/choose) in English or Chinese. Describe your goal, what happened, and what you expected. For bugs, include reproduction steps and the version if known. Remove personal data, credentials, and private business information from any screenshots.
- **Security vulnerabilities**: do **not** report them publicly; follow [SECURITY.md](SECURITY.md).
- **Larger changes** (a new feature, an interface contract change, or an ontology format change): open an issue so the design is aligned before writing code.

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
5. Update the public documentation in the same pull request when you change user-visible behavior. `docs/zh/` and `docs/en/` are the single source of the public documentation; change both languages together, then run `pnpm build:skills` to refresh the bundled copies under `ontoplato-product-guide`. In English text, use the names shown in the product's English interface.
6. Write commit messages (subjects and bodies) and new or changed source-code comments in English. Use `type: description` for commit subjects, for example `fix: keep relationship order when saving ontomap`.
7. Target `develop`. Use an English title in the form `type: description` and the [pull request template](.github/pull_request_template.md). You can write the body in English or Chinese. If supplying a body via CLI or an agent, use the same sections. Include a public issue reference such as `Refs #<number>` when relevant. A small independent fix needs no placeholder issue.
8. Mark a draft ready when it can be reviewed. Resolve review comments and wait for `checks` and `integration` to pass, along with `Documentation` when changing `docs/`. A maintainer merges the reviewed change.

`develop` is the daily development line; `release/<major>.<minor>` carries release-candidate stabilization and same-minor patch fixes (merged back into `develop` via merge commits, never squashed); `main` holds formal releases only and fast-forwards from `release/<major>.<minor>`. Pushing `v<major>.<minor>.<patch>-rc.<N>` on `release/*` publishes `<version>` and `rc` (without advancing `main` or `latest`); pushing `v<major>.<minor>.<patch>` on `main` publishes `<version>` and `latest`.

Do not commit real configuration, credentials, or private business data.

## How maintainers handle issues and pull requests

1. **Triage.** Check [unclassified issues](https://github.com/ontomato-ai/OntoPlato/issues?q=is%3Aissue+is%3Aopen+no%3Alabel) and [PRs awaiting a first review](https://github.com/ontomato-ai/OntoPlato/pulls?q=is%3Apr+is%3Aopen+draft%3Afalse+review%3Anone). Classify the request with `bug`, `enhancement`, `question` or `documentation`. Give a concrete next step. For duplicates, link the original and preserve any new evidence.
2. **Clarify and decide.** Ask for the smallest missing detail and use `needs-info` until it arrives. Use `accepted` once the scope is agreed. It carries no delivery date. Add a milestone only for a planned release. Use `help wanted` for a contribution with a clear scope and `good first issue` when a newcomer has enough context to start.
3. **Review.** Check the stated problem, scope, verification and user impact. Say what blocks merging and distinguish optional suggestions. On the issue, link each related PR and explain what remains. Use plain references in PRs and commits to avoid [closing an issue automatically](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue).
4. **Follow up.** Once all parts have merged, replace `accepted` with `awaiting-release` if users still need a published build. When available, link the applicable release, distinguish previews from stable builds and give a verification step. Remove the waiting label and close with the outcome. Questions and declined requests can close with an answer or explanation. Revisit the same thread if new evidence changes the outcome.

## 中文参与指引

- 先看[求助说明](SUPPORT.md#简体中文)和[社区行为准则](CODE_OF_CONDUCT.md#简体中文)。较大改动先在 Issue 对齐目标。小修可以直接提 PR。
- 从 `develop` 创建分支，PR 也选 `develop`。一条 PR 解决一件事。用英文写标题、提交信息和新增代码注释，正文可用中文。网页、命令行和智能体都使用[同一份模板](.github/pull_request_template.md)。有公开 Issue 就用 `Refs #编号` 关联，说明解决了哪部分。
- 说明怎么验证、结果如何、还有什么没测。用户可见的改动同步更新中英文文档；改动 `docs/zh/` 或 `docs/en/` 后运行 `pnpm build:skills` 同步 `ontoplato-product-guide` 随包副本。评审意见处理完且相关检查通过后，由维护者合入。提交前请阅读[贡献许可条款](#license-and-contributor-terms)。
- 维护者在原帖说明下一步，缺信息时标记 `needs-info`。确认范围后标记 `accepted`，排期另定。全部改动合入但还没有可用版本时改为 `awaiting-release`。发布后回帖说明适用版本和验证办法，再关闭。重复问题指向主帖，使用求助或不采纳的建议给出答复或原因。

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
