# Create an editable presentation with Python OOXML

Use the current conversation's complete report and existing datasets. Preserve conclusions, statistical scope, units, denominators, sources, and material limitations. Cover every chart and dataset embedded in the report; do not silently drop evidence. Put supplementary detail in an appendix when it does not belong in the main story.

## Compose the story and layout

- Use 16:9 slides (13.333 × 7.5 inches), white backgrounds, navy text `#1F2A44`, muted text `#5B6478`, blue accents `#3B6FE0`, and light dividers `#E4E8F0`.
- Cover: a narrow blue left edge, short topic label, left-aligned title, scope subtitle, and up to four verified metric labels. Keep generous whitespace.
- Summary: up to four metric cards with labels, units and brief interpretation; a light blue takeaway strip and a light orange caveat box when needed.
- Evidence: one question per slide. Use a clear title, short blue rule, a dominant editable chart or table, and concise interpretation beside it. Preserve axes, units, scales, legends, null groups, and truncation warnings. Distinguish zero from missing values.
- Risks: orange markers (`#B45309`) and optional pale orange background (`#FFF7ED`), with short headings and qualified explanations.
- Recommendations: blue numbered steps specifying the owner, action, and expected result when supported by the report. Do not invent recommendations.
- Use editable PowerPoint text, native tables, shapes, and line segments. Do not render charts or complete slides to PNG/SVG images. Construct pie or area geometry in OOXML if needed, or use an equally faithful editable bar chart. Do not silently change the meaning of a chart.
- Main titles are about 21–28 pt, body text 10–16 pt, and footnotes 8–9 pt. Split content across slides before shrinking it excessively. Repeat table headers and source/truncation notes on each continuation page.
- Each evidence slide identifies its source. Retain full source paths in an evidence appendix if they are too long for a footer. Do not requery data or manually duplicate data arrays in the script; read the source JSON files.

## Generate with the Python standard library

Write the report-specific composition in `work/build_pptx.py` and run `python3 work/build_pptx.py` from the workspace root. Do not invoke `render.cjs` and do not install `pip`, `python-pptx`, or any package. The skill directory is read-only; all intermediate files belong in `work/`.

Load the bundled helper with `importlib.util.spec_from_file_location` using its actual mounted path (the directory containing this skill's `SKILL.md`):

```python
import importlib.util
import json
from pathlib import Path

helper_path = Path("<this-skill>/scripts/ooxml.py")
spec = importlib.util.spec_from_file_location("report_ooxml", helper_path)
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)
deck = o.Deck()

# Replace these example labels with verified report content.
shapes = o.page_title(deck, "Verified finding", "Evidence")
shapes += o.bullet(deck, 0.72, 1.6, 11.9, 1.0,
                   "Finding", "Explain its scope and limitation.")
o.footer(deck, shapes, "outputs/reports/example/report.md")
deck.page(shapes)
output = Path("outputs/reports/example/report.pptx")
o.pack(deck, str(output), title="Example report")
assert o.validate(str(output)) == len(deck.slides)
print(output)
```

The helper uses inches for geometry and hundredths of a point for font sizes. It exposes `Deck.shape`, `Deck.text`, `Deck.seg`, `Deck.table`, `Deck.page`, `run`, `para`, `page_title`, `bullet`, `bars`, `footer`, `pack`, and `validate`. Its `bars` function draws editable horizontal bars with a common zero baseline, including negative and zero values. For native tables, calculate row heights for the actual text and split rows explicitly; the primitive does not paginate automatically. Default to at most 12 data rows per page and at least 10 pt body text, with fewer rows for long names or multiline descriptions. The helper estimates wrapped row heights and rejects tables extending into the footer. Leave at least 0.15 inches between the last row and any table note.

Preserve the original report path. Write the actual PPTX beside the report under `outputs/`. Before delivery, validate the ZIP/XML and internal relationships, confirm evidence coverage and totals, and inspect every slide when a preview is available. Fix overflow, overlap, unreadable labels, missing evidence, and blank pages before linking the result. Report unavailable preview checks honestly. Existing PPTs do not update when the report changes.
