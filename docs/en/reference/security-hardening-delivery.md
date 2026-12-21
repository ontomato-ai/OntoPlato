# OntoPlato R-01 to R-11 Security Remediation Delivery

## Delivery status

This package is based on `e7c6fd21d` and contains the product changes, database migrations, targeted tests, and local evidence for R-01 through R-11. It is a candidate for project-site acceptance.

The project team must validate the customer plug-in, target model, deployment topology, proxy policy, and peak load in the customer environment.

## Configuration

The configuration template is [`deploy/.env.example`](../../../deploy/.env.example). Project deployments should place the required values in `.env`. Do not commit real secrets.

| Variable | Default | Project guidance |
| --- | --- | --- |
| `SA_TOKEN_SHARED_STORE` | `false` | Set `true` on every replica sharing PostgreSQL, with the same `SA_TOKEN_JWT_SECRET` |
| `SA_TOKEN_TIMEOUT` | `15552000` | Total session lifetime in seconds |
| `SA_TOKEN_ACTIVE_TIMEOUT` | `-1` | Idle timeout in seconds. `-1` disables it |
| `SA_TOKEN_MAX_LOGIN_COUNT` | `-1` | Maximum concurrent sessions. `-1` means unlimited |
| `ONTOMATO_LOGIN_PROTECTION_ENABLED` | `false` | Set `true` for account and source login-failure protection |
| `ONTOMATO_LOGIN_CAPTCHA_ENABLED` | `false` | Set `true` for risk-triggered CAPTCHA together with login protection |
| `ONTOMATO_LOGIN_CHALLENGE_ENABLED` | `false` | Set `true` after all clients are migrated to the short-lived challenge protocol |
| `ONTOMATO_ACCOUNT_LIFECYCLE_ENABLED` | `false` | Set `true` for global-account, domain-member, and service-key lifecycle policies |
| `ONTOMATO_SECURITY_AUDIT_ENABLED` | `false` | Set `true` for security audit, alert outbox, and offline reports |
| `ONTOMATO_SECURITY_ALERT_WEBHOOK` | empty | Optional HTTPS receiver without credentials, query parameters, or fragments |
| `ONTOMATO_CORS_ALLOWED_ORIGINS` | empty | Use an exact origin list such as `https://portal.example.com` |
| `ONTOMATO_TEMPORARY_PASSWORDS_ENABLED` | `false` | Set `true` to force a password change on first use of temporary passwords |

All replicas must share PostgreSQL, `SA_TOKEN_JWT_SECRET`, and the relevant authentication salts. Restart every Java instance after changing these values and confirm that migrations completed. HSTS remains an HTTPS termination-layer setting. Customer plug-in and target-model endpoints are configured in their own deployment settings.

## Implemented scope

| ID | Product implementation |
| --- | --- |
| R-01 | Site-relative return validation, HttpOnly browser handoff, PostgreSQL-backed short-lived tickets, atomic single redemption |
| R-02 | Per-account and trusted-source counters, temporary lock, authorized unlock, risk-triggered CAPTCHA |
| R-03 | Shared session storage, idle and total lifetime configuration, concurrent-session and revocation controls |
| R-04 | One server-side password policy for creation, initialization, reset, and change-password flows |
| R-05 | Removed generic URL credential fallback and added 60-second single-use action ZIP grants |
| R-06 | Exact-origin CORS configuration for Workbench and Java with preflight and `Vary: Origin` |
| R-07 | Gateway security headers, platform frame restrictions, and report-only CSP |
| R-08 | Reduced public health information, authorized build diagnostics, and correlated error responses |
| R-09 | Short-lived login challenges bound to authentication content and atomically consumed from shared storage |
| R-10 | Optional global-account, domain-member, and service-key expiry and idle policies |
| R-11 | Security audit for login, revocation, lifecycle, role, member, and permission changes with alert outbox and offline reports |

## Local evidence

- 25 targeted Java tests passed.
- Six focused tests for R-01, R-05, R-10, and R-11 passed.
- 24 gateway business regression cases passed, including workspace, agent platform, ontology query, DSL query, Q&A, conversation, streaming protocol, ZIP export, and 700 KB chunked download.
- Dual-instance ticket redemption, cross-instance short-link redemption, expiry and replay rejection, domain-member isolation, service-key expiry, and role-change audit passed.
- The latest five-round read comparison covered 36,000 requests with zero errors. Authenticated-user P95 was 5.782 ms for the baseline and 7.609 ms for the candidate. Throughput was 894.499 requests per second for the baseline and 603.736 for the candidate. The throughput reduction exceeds the local 20% gate, so formal release remains pending.

See the [security remediation acceptance workbook](<C:/Users/uino/.codex/visualizations/2026/12/17/01a28371-17ef-7231-b06f-d170940685cb/outputs/01a28371-17ef-7231-b06f-d170940685cb/OntoPlato安全整改范围评审清单-实施与验收-本轮验证.xlsx>) for the detailed measurements.

## Project-site acceptance checklist

1. Exercise customer plug-in login, redirect, download, and streaming calls.
2. Configure the target model and run real Q&A, conversation, and streaming checks.
3. Validate CORS, HSTS, CSP, caching, and error responses behind the customer HTTPS termination and proxy.
4. Validate query, export, download, and long-connection reconnect behavior with the customer data source.
5. Repeat login, authentication, query, export, and download tests at the customer peak load.
6. Verify alert delivery, backlog recovery, offline reports, and audit permission isolation.

## Release gate

The candidate can become a formal release only after the project team completes the site checks and confirms that the shared-session authentication throughput is acceptable for the customer capacity target.

