---
name: ontoplato-feedback
description: Organize and anonymously submit OntoPlato product issues, bugs, or feature requests to the product feedback platform, returning a feedback ID, claim code, and site URL. Use ontoplato-report for analytical reports and ontoplato-knowledge-submit for saving domain business definitions.
---

# Product Feedback

Help users submit OntoPlato product issues or feature requests to the product team so feedback flows back into product development.

Run `node <this-skill>/scripts/submit.mjs submit <json|@file>` from the workspace root, where `<this-skill>` is the directory containing this `SKILL.md` and `@file` is relative to the workspace root. If you write a temporary JSON payload, place it in a writable workspace directory such as `outputs/feedback.json` (never host `/tmp`).

## 1. Capture the Need Only — Never Include Business Data

A submission carries only three descriptions plus the product version; do not ask users for technical or product designs:

- **`situation`**: What happened, on which screen or during which operation.
- **`want`**: What capability or behavior the user wants.
- **`why`**: Why it matters or how it affects their work.

**Privacy boundary**: Include only the product issue or requirement itself. **Never include customer business data, query rows, accounts, passwords, tokens, or sensitive internal details.** If the user's message contains concrete business records or secrets, strip and summarize them into a generic scenario before showing the draft.

## 2. Always Confirm Before Submitting

Users who haven't submitted feedback yet can also ask their delivery contact to submit it on their behalf.

1. Draft `situation`, `want`, and `why` from the user's description. If any item is clearly missing, ask a brief follow-up to fill it in.
2. Present all three drafted items verbatim to the user and ask for explicit confirmation to submit. **Never run the submit script without the user's explicit confirmation.**
3. Once the user confirms, invoke the script directly without asking again.

## 3. Command, Receipt, and Reply

| Command | Input and output |
| --- | --- |
| `submit <json\|@file>` | Takes a JSON object with non-empty strings `situation`, `want`, and `why`. The script automatically detects the current instance's product version, generates a feedback ID and random claim code, and posts anonymously through the sandbox egress policy without sending local account credentials. Returns `{feedbackId, claimCode, siteUrl, productVersion, status}`. |

After a successful submission, clearly report to the user:

- **Feedback ID** (`feedbackId`)
- **Claim code** (`claimCode`)
- **Site URL** (`siteUrl`) and the included **product version** (`productVersion`)

Only staff who can sign in to the company site with WeCom can claim feedback, check progress on the site, or add details. Explain that assessment starts after a claim and tell users how to follow up.

- **Staff** sign in and use the feedback ID and claim code in the assistant to claim their own submissions. This includes reports filed on a customer's behalf. Give the customer the ID for status inquiries. Never pass the claim code to a customer.
- **If you cannot sign in**, privately share **both the feedback ID and the claim code with your designated delivery contact** so they can claim the feedback and follow up. Do not post them in group chats, tickets, or public channels. Keep the ID to ask your contact for updates.

## 4. Handling Failures

If submission fails because the network is unreachable, times out, or is blocked by the deployment or domain sandbox egress policy, report honestly that the feedback was not submitted along with the exact reason. Never bypass egress restrictions or claim success.
