# Make the Report into a Presentation (PPTX)

Read the actual report in full before choosing slide arguments, keeping conclusions and limitations faithful to it. Carry its conclusions, charts, and tables into the deck, splitting slides when needed. Write a JSON slide plan to `work/slides.json` (a deterministic plan for the renderer, not a second report or data store). Focus each slide on one point, and use plain text only—never arbitrary Markdown or HTML. **Every `.chart.json` and `.dataset.json` embedded in the report must appear in the slide plan**, or the renderer rejects it.

Open with a decision summary, organize the body around the evidence, and close with limitations and next steps. State findings in slide titles. Use the summary layout only when the report has a clear, verified lead metric. Use lines for trends, bars for category or ranking comparisons, and tables for precise lookup. Avoid repeating the same finding across charts.

## Slide Plan Example

```json
{
  "report": "outputs/reports/sales/report.md",
  "title": "Sales review",
  "cover": {"title":"Sales review","subtitle":"November results","style":"business"},
  "slides": [
    {"layout":"summary","title":"Growth is concentrated in one region","metric":{"value":"72%","label":"Share of sales growth from this region"},"bullets":["Keep the comparison period and denominator from the report."]},
    {"layout":"chart","title":"Compare regional sales","takeaway":"State the report's conclusion.","chart":"outputs/sales.chart.json"},
    {"layout":"table","title":"Verified regional figures","dataset":"outputs/sales.dataset.json"}
  ]
}
```

## Schema Rules

- **Top-level fields**: `report` (a `.md` path under `outputs/` with no `..`), `title` (non-empty string), optional `cover`, and a non-empty `slides` array; unknown fields are rejected.
- **Cover configuration (`cover`)**: Apply custom user instructions while retaining facts and limits. If the user supplies cover settings, copy them verbatim into `cover`: `false` omits the cover; otherwise set `title` (up to 120 characters), optional `subtitle` (up to 160 characters), and `style` (`business` or `minimal`, default `business`). Copy supplied `accent` (`#rrggbb` hex color) or `image` (staged PNG/JPEG path) verbatim as well—the renderer places the image beside the cover text preserving aspect ratio. Omit fields when absent. When `cover` is omitted, the renderer creates a business cover with the deck title and built-in artwork. A short subtitle can establish the scope or time range. The `business` style uses built-in artwork whenever an uploaded image is absent.
- **Slide entries (`slides[]`)**: Every slide requires `title` and `layout`, plus optional `takeaway`:
  - `layout: "text"`: requires non-empty `bullets` string array;
  - `layout: "summary"`: `metric` contains only `value` (1–20 characters, including the unit) and `label` (1–72 characters, defining the metric). Add 1–3 supporting `bullets` of up to 150 characters each, retaining material limitations.
  - `layout: "chart"`: requires `chart` (`.chart.json` path under `outputs/`);
  - `layout: "table"`: requires `dataset` (`.dataset.json` path under `outputs/`), with optional `range` and `summary`.
- **Paths and data fidelity**: `chart` and `dataset` paths must already be referenced by the report and are relative to the workspace root, not the report directory. Apart from a verified summary metric, never transcribe chart or table values into the plan, requery data, or copy filtered browser table state. The renderer reads original ECharts options and dataset columns/rows directly, preserving units in column labels as well as `0`, `false`, and `null`; full tables paginate automatically with repeated headers and source/truncation notes. For a deliberate subset, set `range: [start, end]` (zero-based, end exclusive) and a user-language `summary` describing the scope—the renderer labels the exact range and total row count. Never silently drop rows or omit truncation warnings.

## Rendering Command

Run from the workspace root (where `<this-skill>` is the `ontoplato-report` skill directory; pass `--font-root <path>` if using a custom font root):

```sh
node <this-skill>/scripts/render.cjs work/slides.json
```

- Keep the existing report path unchanged (including reports not named `report.md`); never rename it or create symbolic links, as output snapshots require regular files.
- The renderer writes a `.pptx` sharing the report's basename beside the report. Keep intermediate plans in `work/`; the skill directory is read-only. Link the generated `.pptx` in the final reply body.
- The renderer uses bundled ECharts SVG SSR (with animation disabled) and resvg WASM to produce PNG images for PptxGenJS, never embedding SVG. Broken charts, invalid sources, or missing fonts are errors to fix. It relies on `WenQuanYi Micro Hei` (`fonts-wqy-microhei`) and `DejaVu Sans` (`fonts-dejavu-core`) in the runtime image without installing packages at runtime.
- **`--font-root` directory layout**: the default font root is `/usr/share/fonts/truetype`, and the script reads two fixed relative paths underneath it—`wqy/wqy-microhei.ttc` and `dejavu/DejaVuSans.ttf`. When rendering outside the platform (for example on macOS or hosts without Linux system font paths), stage a directory containing those two relative paths (`<font-root>/wqy/wqy-microhei.ttc` and `<font-root>/dejavu/DejaVuSans.ttf`) and pass `--font-root <font-root>`.
- Chart colors follow the bundled `resources/chart-theme.json` derived from platform design tokens; do not invent or replace the platform palette. Use `fontFamily: "DejaVu Sans"` for Arabic labels and `WenQuanYi Micro Hei` for Chinese labels.
