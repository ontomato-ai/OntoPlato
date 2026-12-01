# Application entry

The public catalog resolves the actual entry and checks its `Enter` object policy in
the caller's domain. The entry key is stable when the display name or URL changes.
On first registration, the selected entries are granted to the default domain-member
policy. Later opening requests are submitted for approval. Application maintenance
and entry admission have separate checks.

Browser authentication calls `PUT /platform/applications/entry-cookie` with tk or
`X-API-Key`, and calls DELETE on logout, including API Key browser sessions. The
`ontomato_app_entry` cookie is HttpOnly, SameSite=Lax, scoped to the deployment prefix,
and Secure only at an HTTPS entry. Its value is the credential itself. Connected
applications are trusted code and receive the cookie and normal API credentials.

Connected registration, the upstream allowlist, gateway forwarding and backend
identity verification are documented in the public
[application catalog](../../../../ontomato/packages/data-engine-core/docs/application-catalog.md#connected-applications).

Connected registration uses `applications.connected.create`. The domain administrator
role receives management operations through the edition's issuance rule. Other
roles use their assigned management policies. Existing applications also require
application maintenance eligibility. The public catalog owns the registration and
connection data.

Deployment/browser acceptance and module 3 integration are performed by the controller
on 128 after integration; local compile results do not establish these outcomes.
