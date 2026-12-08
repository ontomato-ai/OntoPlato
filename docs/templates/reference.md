<!--
Template: Reference (参考)
Use for lookup-oriented, factual specifications: configuration variables, API/MCP endpoints, SPI contracts, CLI options, or status codes.
Keep prose neutral and terse. Do NOT mix tutorials or long conceptual essays into a reference page; link to them instead.
Delete all HTML comments before committing.
-->

# <Reference Title>

<!-- One-sentence scope: name the exact interface, file, or contract documented here and its version or authoritative source. -->
This reference documents <configuration keys / endpoints / SPI interfaces / CLI options> for OntoPlato <version or contract version, e.g., `api1`>.

## Overview

<!-- Concise summary of where the file or endpoint lives, authentication requirements, and contract version. -->

- **Location / Base path**: `<path or URL prefix>`
- **Authentication**: `<Required header/token or N/A>`
- **Contract version**: `<e.g., api1 / OpenAPI version / N/A>`

## Summary table

<!-- Scannable quick-lookup table. Adapt columns to the artifact type (Config: Variable / Default / Required / Description; API: Method & Path / Auth / Description; Status: Code / Meaning / Action). -->

| Name | Type / Format | Default | Required | Description |
| --- | --- | --- | --- | --- |
| `<ITEM_A>` | `<string>` | `<default>` | Yes / No | <Concise, self-contained description.> |
| `<ITEM_B>` | `<integer>` | `<default>` | Yes / No | <Concise, self-contained description.> |

## Detailed specifications

<!-- Group related entries into self-contained H3 subsections so an Agent can read a single subsection in isolation. -->

### `<Section or Endpoint A>`

- **Purpose**: <What it configures or returns.>
- **Constraints**: <Valid range, allowed characters, mutual exclusions, or reload requirements.>
- **Example**:

```yaml
# Minimal valid example using RFC 5737 / RFC 2606 placeholders only
key: value
```

### `<Section or Endpoint B>`

- **Purpose**: <What it configures or returns.>
- **Error / status codes**:

| Code / Status | Meaning | Caller action |
| --- | --- | --- |
| `<401>` | <Meaning> | <What the caller or operator should do> |
| `<422>` | <Meaning> | <What the caller or operator should do> |

## Compatibility and limits

<!-- State version notes (e.g., "Since 5.1"), deprecation notices, and hard limits explicitly. -->

- <Explicit limit or compatibility rule.>

## Related documentation

- [<How-to page>](<relative-path.md>) — <Step-by-step usage procedure.>
- [<Concept page>](<relative-path.md>) — <Design model behind this contract.>
