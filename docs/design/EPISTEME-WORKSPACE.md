# Episteme inquiry workspace

Episteme opens on a knowledge inquiry, with sources and maintenance tools beside the question instead of a document-management landing page. This composition follows the Agent workspace in DESIGN.md and the evidence/side-panel rules in AGENT-INTERACTIONS.md.

## Information architecture

| Region | Role | Behavior |
| --- | --- | --- |
| Application column | Identity, knowledge scope and history | New inquiry, explicit knowledge-space selector, twelve recent readable question records, workspaces and maintenance entries |
| Inquiry | Ask, read and verify | Persistent draft while moving between workspaces, evidence-backed answers, numbered citations, source disclosure and feedback |
| Working panel | Inspect and act | Documents, graph, retrieval, object knowledge, terms, governance, or an exact cited passage/fact snapshot |
| Processing drawer | Background work | Actual ingestion stages, failures and links to completed documents |

The default route opens the inquiry. Existing `view`, `documentId`, `passageId` and `versionId` links continue to open their working surfaces. The current knowledge-space identifier travels with workspace navigation.

## Layout and visual hierarchy

The application column uses the existing panel surface and a compact identity. The inquiry is a continuous reading surface, with a restrained welcome, three actionable task starters and a bottom composer. There is one primary submit action. Source references use small numbered controls rather than repeating long document titles beneath every sentence.

The working panel fills the main area, with a compact title and a return-to-inquiry control. The inquiry folds into a lower-right button using the shared floating composer visual language. Opening it reveals the preserved inquiry and composer above the page bottom; folding it preserves the draft and pending response without reserving page space. Selecting another workspace folds it again. On narrow widths the application column opens as an overlay. The main question remains mounted while a source is inspected. Answer modes use radio rows with brief descriptions; document version scope is a separate segmented choice.

Use the existing source reader, document graph, review component and governance surfaces. Do not duplicate their mutation logic or move permission checks into the composition layer.

## Current capability boundary

The inquiry uses the existing evidence-backed `/episteme/answer` contract. Every submitted question is an independent retrieval against the explicit knowledge space and answer/version mode. The visible thread retains questions during the current visit; saved question records come from the existing authorized records API. Reload restores individual records through history, not a new persistent multi-turn session protocol.

Task starters open actual workspaces or the document upload dialog. They do not claim to invoke an autonomous ingestion or governance agent. Upload, publication, review, adoption and other writes retain their existing user controls and authorization. Stopping a question cancels the browser wait; it does not claim that server execution was terminated. A stale answer is ignored after a scope change.

## Acceptance

- New entry opens an inquiry; deep links still identify the same source and version.
- A draft and answer survive opening and closing a working panel and folding the floating inquiry.
- Changing knowledge space clears the previous inquiry and cancels its pending client request.
- The current scope and answer mode remain visible near the question.
- History and answer failures offer recovery; insufficient evidence stays explicit.
- Citation clicks retain the question and inspect the exact source in the working panel.
- Newlines, IME confirmation and repeated submission cannot accidentally send extra questions.
- Review, upload and governance retain their existing business behavior.
