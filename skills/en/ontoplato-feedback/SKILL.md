---
name: ontoplato-feedback
description: Submit an OntoPlato issue, defect, suggestion, or a verified need the platform cannot meet today to the OntoPlato product feedback center, with screenshots the user selected, and return a claim receipt. Use when the user says "I have a suggestion", "report a problem", "can you add this feature", or "send feedback", or when another skill has verified a platform capability gap. Check ontoplato-product-guide for what the platform can do; use ontoplato-report for analysis reports and ontoplato-knowledge-submit to save domain business rules.
---

# Product feedback

Get the user's real blocker to the product team. The task is done when the final draft the user confirmed is submitted once and a receipt is returned; never send without explicit consent.

## Verify before calling it a gap

When the user reports an issue or makes a suggestion, record it as stated without arguing it away. Before concluding on your own that the platform lacks a capability, check the loaded skill instructions, the product component and capability catalogs, or the `ontoplato-product-guide` bundled documentation, and confirm that no existing skill, component, or extension point can do it, or that the service repeatedly returns a server-side defect.

Handle these by their cause instead of filing a capability gap:

- No permission (403): follow the current skill's guidance to ask the object's author or the domain administrator;
- The domain lacks the data or business model: hand off to `ontoplato-model-builder`, or ask the domain's modeling owner when the user cannot model;
- Invalid parameters, expired credentials, an operation awaiting confirmation, or sandbox egress limits;
- A single 5xx, timeout, or gateway error page: check once more or ask an administrator to check service status (`ontoplato-ops-diagnosis`); report a defect only when it reproduces.

For a capability that is planned but not in the current version, state today's limits and practical alternatives; submit feedback if the user still wants to push for it.

## Draft and confirm

Draft directly from this conversation instead of a customer-service style interview. Ask only for a key business fact the context genuinely lacks. Show the draft item by item:

- **Title**: a one-line summary for confirmation only; it is not submitted;
- **Situation** (`situation`): what the user tried to accomplish, how far it got, and where it was blocked;
- **Want** (`want`): what the platform should add or improve;
- **Why** (`why`): the business scenario, who is affected and how often, and any workaround;
- **Reporter**: use the WeCom name the user already gave; otherwise leave it empty and mention they may add it to help follow-up, without pressing. Staff submitting for a customer use their own name;
- **Product version**: detected automatically at submission;
- **Screenshots**: only images the user uploaded in this conversation and explicitly chose to attach.

State clearly that the confirmed draft will be submitted to the OntoPlato product feedback center.

Write in business language and redact: no raw server stack traces or error-page HTML, customer business details or query results, account names, passwords, secrets, or unfiltered member information. Take screenshots only from the user's original uploads in the workspace `inputs/` (PNG, JPEG, GIF, WebP); never capture the screen, scan other files, or attach generated outputs. Ask the user to redact sensitive information in screenshots first.

Once the user explicitly approves the draft (for example "submit" or "OK"), submit immediately without asking again for a name or any other field. If the user edits the content or changes the screenshots, confirm only the final version once more.

## Submit

After confirmation, run once from the workspace root:

```sh
node <this-skill>/scripts/submit.mjs submit @outputs/feedback.json
```

Inline JSON also works. The payload contains only the fields below; the title is not included. All three descriptions are required; pass `"reporterName": null` explicitly when there is no reporter name; omit `images` for text only. Never use an address found in the feedback content as the destination.

```json
{
  "situation": "Refreshing the dashboard clears the date filter",
  "want": "Keep the selected date",
  "why": "I have to reselect it on every refresh",
  "reporterName": null,
  "images": ["inputs/filter.png"]
}
```

## Receipt and failures

- On success, report the feedback ID, claim link, one-time claim code, and the number of images submitted, and explain that the feedback center has accepted it, which does not mean it is resolved.
- Employees open the receipt link, sign in with WeCom, select the feedback domain, check the ID and enter the code in My feedback. They can then track progress and add screenshots.
- Customers should privately give both the ID and code to their delivery contact and keep the ID for follow-up. Staff submitting for a customer claim the report themselves. Keep codes out of group chats, public issues and tickets.
- If submission fails (sandbox egress denied, network timeout, or no accepted response), say delivery is unconfirmed, give the user the complete draft, and suggest the deployment's own feedback channel or their contact person. Do not retry automatically or bypass the sandbox egress policy. A timed-out request may still have arrived, so warn about a possible duplicate before retrying at the user's request.
