# Edit a user's personal board

Use this recipe when the user chose **Edit with an agent** on one of their personal board tabs (`/home`) and asks you to
change that board's layout, add a chart or rename things. A personal board is a product panel the user
owns; its tab title is the panel's own `name`.

## Boundary: the agent never reads or saves a personal board

An agent run is not an interactive login (`interactiveLogin=false`), so both `GET /api/platform/home/boards/<panelId>/source`
and `personalBoards.savePanel` refuse it. **Do not** call them directly, and do not save through `panels.save`,
`projections.save` or `metrics.save` instead. The loop is:

1. **The signed-in host reads the source**: only when the user explicitly chooses **Edit with an agent** in the tab menu
   of one of their own personal boards does the host bind that board, read **only that one** board, and hand it to the
   user's next message as the input file `inputs/personal-board-<panelId>-r<revision>.source.json`. Ordinary messages never
   carry a board, even with a board open beside the conversation, and later messages carry no new copy. Without that file
   the user has not asked for an edit: ask them to choose **Edit with an agent** on the board they want changed. Write the
   candidate only for the `panelId` of the source you were given; a candidate for any other board is refused unread.
2. **You edit and check in your workspace**: change the source with this skill's rules and run `panel check`.
3. **You write a candidate**: `outputs/boards/<name>.board.json`, exactly the input of `personalBoards.savePanel`.
4. **The user previews and confirms**: the user presses **Review and save board** on that result, sees a preview of the
   candidate and what changes, and only their confirmation makes the host run `personalBoards.savePanel` as them. Until they confirm, the board is unchanged; say plainly that this is a draft.

## The source file

```json
{
  "kind": "ontoplato.personal-board-source",
  "panelId": "<board panel ID>",
  "name": "Weekly operations",
  "revision": 7,
  "content": { "html": "…", "module": "…", "style": "…", "messages": { "en": { … } } },
  "manifest": { "state": { … }, "members": { … } },
  "theme": { … },
  "projections": [
    { "id": "<personal projection ID>", "revision": 2, "definition": { "componentId": "@ontomato/sdk:MetricChart", … } }
  ]
}
```

`projections` are the board's own personal projections (the charts and tables pinned to it); panel members reference them
by `target.projectionId`.

## Steps you can follow

```bash
# 1. Split it into one panel directory panel check understands (panel.json + panel.html + panel.mjs); personal projections apart
mkdir -p work/board/panel work/board/projections
node -e '
const fs = require("fs");
const src = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const dir = "work/board/panel";
fs.writeFileSync(`${dir}/panel.html`, src.content.html);
if (src.content.module) fs.writeFileSync(`${dir}/panel.mjs`, src.content.module);
if (src.content.style) fs.writeFileSync(`${dir}/panel.css`, src.content.style);
fs.writeFileSync(`${dir}/panel.json`, JSON.stringify({ name: src.name, description: "", visibility: "private",
  manifest: src.manifest, content: { messages: src.content.messages ?? {} }, ...(src.theme && { theme: src.theme }) }, null, 2));
for (const p of src.projections) fs.writeFileSync(`work/board/projections/${p.id}.json`, JSON.stringify(p.definition, null, 2));
' inputs/personal-board-<panelId>-r<revision>.source.json

# 2. Edit panel.html / panel.mjs / panel.json / projections/*.json as asked, then check
panel check work/board/panel
```

Fix what `panel check` reports until it passes. The board's own personal projections are readable only by the user, so `panel check` may list references to them as unchecked: keep those references and tell the user plainly which ones could not be checked. Keep the change minimal: touch only the members and layout the user asked
about, and never rename existing member or projection IDs. A new personal projection gets a new UUID as its ID and
`expectedRevision: 0`. Charts stay `MetricChart`: `config.chartFile` is a stored chart file (empty dataset, no embedded
`ontomato.metric`) and `data.result` reads the MetricView output.

```bash
# 3. Assemble the candidate (exactly the personalBoards.savePanel input)
node -e '
const fs = require("fs");
const src = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
const dir = "work/board/panel";
const panel = JSON.parse(fs.readFileSync(`${dir}/panel.json`, "utf8"));
const read = (f) => fs.existsSync(`${dir}/${f}`) ? fs.readFileSync(`${dir}/${f}`, "utf8") : undefined;
const before = new Map(src.projections.map((p) => [p.id, p.revision]));
const projections = fs.readdirSync("work/board/projections").map((f) => {
  const id = f.replace(/\.json$/, "");
  const definition = JSON.parse(fs.readFileSync(`work/board/projections/${f}`, "utf8"));
  const old = src.projections.find((p) => p.id === id);
  return old && JSON.stringify(old.definition) === JSON.stringify(definition) ? null
    : { id, expectedRevision: before.get(id) ?? 0, definition };
}).filter(Boolean);
const candidate = {
  panelId: src.panelId,
  expectedRevision: src.revision,
  content: { html: read("panel.html"), ...(read("panel.mjs") && { module: read("panel.mjs") }),
    ...(read("panel.css") && { style: read("panel.css") }), ...(panel.content?.messages && { messages: panel.content.messages }) },
  manifest: panel.manifest,
  ...(panel.theme && { theme: panel.theme }),
  projections,
};
fs.mkdirSync("outputs/boards", { recursive: true });
fs.writeFileSync(process.argv[2], JSON.stringify(candidate, null, 2));
' inputs/personal-board-<panelId>-r<revision>.source.json "outputs/boards/weekly-operations.board.json"
```

Candidate rules:

- `expectedRevision` is the source file's `revision`. If the board changed since, the save is refused: ask the user to
  choose **Edit with an agent** on the board again and redo the change on the new source.
- `projections` holds only the personal projections this change adds or changes, each with its previous `revision`
  (`0` for a new one).
- Nothing else: no data rows, no query results, no other board.

## Reply to the user

Show the candidate as a file link (`[Weekly operations (candidate)](outputs/boards/weekly-operations.board.json)`), list
briefly which members and layout changed, and say `panel check` passed. Say clearly that it is **not saved yet**: the user
presses **Review and save board** on that result, and until then the board stays as it was.
