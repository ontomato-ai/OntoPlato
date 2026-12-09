# The platform serves the governance session itself.
#
# Layered over the running candidate so the image carries only the two changed
# modules: the route that signs the reader's assertion, and the mount that
# exposes it. The runtime executes the TypeScript sources directly, so no build
# step is involved.
FROM datagov-fusion/workbench-candidate:sources-r71

COPY datagov-session.ts /app/packages/workbench-server/src/api/routes/datagov-session.ts
COPY create-app.ts /app/packages/workbench-server/src/http/create-app.ts
