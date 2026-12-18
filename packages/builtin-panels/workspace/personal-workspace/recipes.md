# Personal Workspace Panel Guide

This panel (`builtin-product-personal-workspace`) is the user's home at `/home`, and `/home` always opens it: a greeting
and a tab bar of **personal boards**. The first tab, **Overview**, says how boards are made (create, attach an existing
panel, pin from a conversation) above a small grid of the user's scheduled tasks and pinned objects; every other tab is
one personal board, a product panel opened at `/home?board=<panelId>`. The deep-linked state `board` holds that panel ID;
the panel keeps `selectedBoard` (`platform:ProductPanel`, placed by `activeBoard`) and the tab strip's `boardTab` in step
with it. A tab's title is always the panel's own `name`. Asking an agent and recent conversations live in the workbench
(`/agents/chat`), not on this page.

## 1. Overview layout, visibility and opening preferences (in-place state)

When the user asks to rearrange the Overview blocks, resize them, hide/show one (`tasks`, `objects`), or change drawer
vs. full-page opening, update the panel's personal state directly — no copy:

- `overviewLayout` (`kind: "grid-layout"`, personal): 12 columns, group `workspace`, item IDs `["tasks", "objects"]`.
  Each item is `{ id, colSpan, rowSpan, hidden? }` (`colSpan` 3..12, `rowSpan` 2..8).
- `openModeObjects`, `openModeTasks` (`"drawer"` | `"page"`, personal).

## 2. Personal board tabs (registered operations, never raw endpoints)

The tabs are `platform:PersonalBoard.list` (member `boardTabs`). Each row's primary key is the board's panel ID; its
fields carry `revision`, `scope` (`personal` | `domain`), `layoutKind` (`standard` | `custom`), `editable` and
`available`. Every change goes through a registered `personalBoards.*` operation:

| User asks to… | Operation | Notes |
| --- | --- | --- |
| Open a board / go back to Overview | state `board` (the panel ID) | `null` is Overview. |
| Create an empty board | `boardActions.create` (`personalBoards.create`, `{ name }`) | Appended and selected. |
| Add an existing panel as a tab | `boardActions.attach` (`personalBoards.attach`, `{ panelId }`) | Nothing is copied. |
| Rename a board | `boardTabs.rename` (`personalBoards.rename`) | Changes the panel's `name`, which is the tab title; bound to the row's `revision`. |
| Remove a tab but keep the panel | `boardTabs.detach` (`personalBoards.detach`) | Never deletes the panel. Use this for a domain board or one the user does not own. |
| Delete their own personal board | `boardTabs.remove` (`personalBoards.delete`) | Only `scope = personal` and `editable`; deletes the panel and its unused personal dependencies. Say plainly this is not "remove from tabs". |
| Turn a board into an application | `boardActions.promoteToApp` (`personalBoards.promoteToApp`, `{ panelId, name? }`) | Copies under new IDs into an application draft. `PERSONAL_DEPENDENCIES_BLOCK_PROMOTION` lists the personal metrics, projections, panels or read functions to share or replace first. |

A tab whose `available` is `false` can no longer be opened by the user; only "remove from tabs" applies to it.

## 3. Pinning conversation results

Charts, datasets and reports are pinned from the conversation (`personalBoards.pin`, the conversation's `pinToBoard`
operation). The pin sends only the artifact reference and the target; the server verifies the artifact. Only a
`standard` board takes pins; a `custom` board is a freely authored panel, so a pin aimed at it opens a new standard tab
instead and the user is told.

## 4. Editing a personal board with an agent

An agent run never reads or saves a personal board itself (its `interactiveLogin` is false), and an ordinary message
never carries a board, whatever page is open beside the conversation. The loop is:

1. The user explicitly chooses **Edit with an agent** in the tab menu of one of their own personal boards (the tab row
   action `editWithAgent`, offered only when the row is `available`, `scope = personal` and `editable`). The workbench
   conversation opens at `/agents/chat?editBoard=<panelId>` with that board beside it and an opening sentence in the
   composer; the host checks the board against the user's own boards and binds it to the user's next message.
2. Only that message carries the board: the signed-in host reads `GET /api/platform/home/boards/<panelId>/source` for that
   one board and attaches it as `inputs/personal-board-<panelId>-r<revision>.source.json`
   (`kind: "ontoplato.personal-board-source"`, with `content`, `manifest`, `revision` and the board's personal
   `projections`). If the source cannot be read or uploaded, the message is not sent and the user sees why. Later
   messages carry nothing unless the user chooses **Edit with an agent** again.
3. The agent edits the source in its workspace with `ontoplato-panel-builder` and runs `panel check`.
4. The agent writes the candidate as `outputs/boards/<name>.board.json`: exactly the `personalBoards.savePanel` input
   `{ panelId, expectedRevision, content, manifest, theme?, template?, projections: [{ id, expectedRevision, definition }] }`,
   where `panelId` is the board it was given and `expectedRevision` is the source file's `revision` (and `0` for a new
   projection). A candidate for any other board is refused without being read.
5. The user opens that result, sees a still preview of the candidate and what it changes, and **Confirm and save** runs
   `personalBoards.savePanel` as them. A board changed since the source was read is refused, and a candidate whose stored
   board could not be checked cannot be saved; the agent redoes the change on the current board. Until the user
   confirms, the candidate is an unsaved draft — say so.
