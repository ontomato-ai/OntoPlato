# Report presentation generation

The report skill uses Python's standard library to generate editable OOXML.
The agent reads the report and existing datasets, writes a report-specific
composition in `work/build_pptx.py`, and loads the bundled `scripts/ooxml.py`.
Text, tables, charts, and layout remain editable PowerPoint objects.

`ooxml.py` supplies the common slide primitives, light palette, table geometry,
editable bars, ZIP packaging, and package validation. It does not choose a
report's narrative or automatically paginate tables. The skill guide requires
explicit pagination and visual inspection of the generated slides.

Run `pnpm build:skills` to copy the helper into both
`skills/{zh,en}/ontoplato-report/scripts/`. `pnpm check:skills` checks the
generated copies. Workbench image builds also copy the helper when building
the report binaries. No package installation is needed in a running session.

The older Node renderer remains available for existing direct integrations;
the report skill no longer instructs agents to use it. Its CJS bundle and
ECharts/resvg assets are still built by `build:binaries`. Fonts used by the
PPTX must be available in the viewer; editable text can render differently
when a viewer substitutes fonts.

Run `node --test scripts/report-ooxml.node-test.mjs` from the repository root
to check package relationships, editable shapes, text escaping, table sizing,
and invalid geometry.
