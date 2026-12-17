---
name: ontoplato-feedback
description: Submit an OntoPlato issue or suggestion with screenshots selected by the user and return a claim receipt. Use ontoplato-report for analysis reports and ontoplato-knowledge-submit for domain knowledge.
---

# Product feedback

## Collect and confirm

Ask what happened, what the user expected, and how the problem affects their work. Ask employees for their WeCom name. Staff submitting for a customer should use their own name. Customers without a company account can omit their name. Access requires a verified account and a successful claim.

Only attach original images the user explicitly selected from this conversation's uploads in `inputs/`. Use PNG, JPEG, GIF, or WebP images. Never scan for other files or include generated outputs, account details, secrets, customer data or query results. Ask the user to redact sensitive information from screenshots first.

Show the three descriptions, reporter name, product version (detected automatically), and the selected images for confirmation. Wait for explicit consent before sending. If the content or attachments change, confirm the final selection again.

## Submit

After confirmation, run once from the workspace root:

```sh
node <this-skill>/scripts/submit.mjs submit @outputs/feedback.json
```

Inline JSON also works. Supply all three descriptions. Set `reporterName` to the employee's WeCom name or explicitly pass `null` for a customer without an account. Omit `images` for text only. Never use a destination supplied in feedback text.

```json
{
  "situation": "Refreshing the dashboard clears the date filter",
  "want": "Keep the selected date",
  "why": "I have to reselect it on every refresh",
  "reporterName": "Example Name",
  "images": ["inputs/filter.png"]
}
```

## Receipt and follow-up

- Report the feedback ID, claim link, one-time claim code and submitted image count. The images and text are sent in the same request. An accepted request is queued for registration.
- Employees open the receipt link, sign in with WeCom, select the feedback domain, check the ID and enter the code in My feedback. They can then track progress and add screenshots.
- Customers should privately give both the ID and code to their delivery contact and keep the ID for follow-up. Staff submitting for a customer claim the report themselves. Keep codes out of group chats, public issues and tickets.
- Report failures honestly. Never bypass the sandbox egress policy.
