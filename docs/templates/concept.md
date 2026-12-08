<!--
Template: Concept (讲概念 / Explainer)
Use when explaining what a capability or subsystem is, how it works, and where its boundaries lie.
Do NOT put step-by-step installation procedures or exhaustive configuration tables here; link to How-to and Reference pages instead.
Delete all HTML comments before committing.
-->

# <Concept Title>

<!-- One-sentence conclusion: define what this concept is, who needs to understand it, and what problem it solves. -->
<Concept Name> is <what it is> in OntoPlato, used to <primary purpose and value>.

## Overview

<!-- Short plain-language summary (2–4 sentences or 3 concise bullets) so an Agent or reader gets the core mental model immediately. -->

- **<Key aspect 1>**: <One-sentence summary.>
- **<Key aspect 2>**: <One-sentence summary.>
- **<Key aspect 3>**: <One-sentence summary.>

## How it works

<!-- Explain the architecture, lifecycle, data flow, or decision rules. Make this section self-contained without assuming the reader read earlier pages. -->

<!-- Optional diagram: provide both light and dark assets under docs/assets/ if adding an SVG, and always explain the flow in text as well. -->

1. **<Stage 1>**: <What happens, which service owns it, and what contract or permission is checked.>
2. **<Stage 2>**: <What happens next and where state is persisted.>
3. **<Stage 3>**: <Final output or side effect.>

## Key components and terminology

<!-- Optional table mapping the main objects, roles, or states involved in this concept. Keep English terms aligned with docs/glossary.md. -->

| Component / Term | Responsibility | Boundary |
| --- | --- | --- |
| <Term A> | <What it owns> | <What it does not do> |
| <Term B> | <What it owns> | <What it does not do> |

## Boundaries and trade-offs

<!-- Document only shipped behavior. State explicit preconditions, unsupported cases, and security or isolation limits. -->

- **<Boundary 1>**: <Exact condition and runtime behavior when violated.>
- **<Boundary 2>**: <Explicit limit or unsupported scenario in the current version.>

## Related documentation

<!-- Link to the How-to and Reference pages that build on this concept. -->

- [<How-to page title>](<relative-path.md>) — <One-line reason to read it.>
- [<Reference page title>](<relative-path.md>) — <One-line reason to read it.>
