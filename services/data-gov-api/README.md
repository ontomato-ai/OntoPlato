# DataGov business backend (domain system of record)

The governance module's pages are backed by this service: projects, ontology, knowledge, mapping, quality and the AI runtime they own. Its source lives here so the module and its backend share one repository and one release line; the service itself stays an independent container.

## Why it is a service and not a platform capability

- It owns a **domain data model** (projects, ontology revisions, knowledge assets, mapping rules) that predates the platform and is not yet expressed as platform objects.
- It needs its **own database** and its own migrations; folding them into the platform's schema would couple two release trains that change at different speeds.
- Pages keep their original behaviour: same routes, same payloads, same error semantics. Moving the container must not change what the product does.

## Boundary

The browser never calls this service directly. The platform exposes authorized proxy reads (domain check, application admission, audit) and the browser talks to the platform origin only. The service holds no platform session and receives no platform user token.

Identity stays in this service for now: the platform authorizes *which domain and application may reach it*, and the service continues to enforce its own project-level rules behind that gate. Unifying the two identity models is a later step, not a prerequisite for deployment.

## Image

```bash
docker build --network none -f services/data-gov-api/Dockerfile.fusion \
  -t ontoplato/data-gov-api:<tag> services/data-gov-api
```

`Dockerfile.fusion` pins an offline base by image id (no registry is reachable on the test host) and copies only this source tree over it, so dependencies, the entrypoint and the license adapter stay as provisioned.

## Deployment

`compose.fusion.yml` runs the API with its own database on an internal network; connection strings and the database credentials come from the environment and are never committed.

## Licensing note

This directory contains the closed-source product's backend. It was moved here at the owner's instruction so the module and its backend share one repository. **Confirm the repository's visibility before publishing**: if this repository is public, the backend must not ship its source and the deployment should reference a private image by digest instead.
## Open-source readiness

This tree is published with the rest of the repository, so it ships **no credentials and no vendor endpoints**:

| Removed default | Now required |
| --- | --- |
| SSO shared secret literal | `SSO_WENSHU_CLIENT_SECRET` (an empty value makes the SSO endpoints fail closed) |
| `superAdmin` target-system password | set the default target system's admin password in the product settings |
| Vendor demo endpoint for the default target | set the endpoint in the product settings |
| Seeded accounts `admin`/`expert`/`modeler`/license admin passwords | `SEED_ADMIN_PASSWORD` (and `SEED_<USER>_PASSWORD` for the others) when `DEBUG` is off; an account without a password is not created |

The development defaults still apply when `DEBUG=true`, which keeps local stacks working, but a production deployment must supply every value above.