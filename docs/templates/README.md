# Documentation Page Templates

Every documentation page under `docs/zh/` and `docs/en/` must serve **one primary purpose** and follow the matching template in this directory. This taxonomy follows the four-type model used by Supabase (Explainer, Tutorial, Guide, Reference) and Grafana (Concept, Tutorial, Task, Reference).

## Choose a template

| Template | Type (zh / en) | Reader intent | Answer it gives | Examples |
| --- | --- | --- | --- | --- |
| [`concept.md`](concept.md) | 讲概念 / Concept | Understand how something works or why it is designed that way | Mental model, architecture, data flow, boundaries, and trade-offs | `architecture.md` |
| [`tutorial.md`](tutorial.md) | 教程 / Tutorial | Learn by completing a guided end-to-end walkthrough from scratch | Concrete steps in order leading to one verified result | `quickstart.md` |
| [`how-to.md`](how-to.md) | 操作步骤 / How-to | Accomplish a specific real-world operational or administrative task | Prerequisites, exact commands or UI steps, verification, and rollback | `deployment/platform-schedules-upgrade.md` |
| [`reference.md`](reference.md) | 参考 / Reference | Look up exact parameters, endpoints, schemas, or error codes | Scannable tables and neutral, version-accurate specifications | `reference/interfaces.md` |

## How to use a template

1. Copy the template into `docs/zh/<area>/<slug>.md` and replace every placeholder (`<...>`) with verified product facts.
2. Delete all `<!-- ... -->` authoring comments before opening a pull request.
3. Translate the finished page into `docs/en/<area>/<slug>.md` in the same pull request, keeping the exact same heading hierarchy, tables, code blocks, and link structure, and using the canonical English UI terms from [`../glossary.md`](../glossary.md).
4. Follow the writing and agent-readability rules in [`../AGENTS.md`](../AGENTS.md).
