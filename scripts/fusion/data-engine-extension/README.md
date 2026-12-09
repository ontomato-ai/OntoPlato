# Data engine extension (additive)

The engine image ships a JRE only and its own classes are compiled for Java 21,
while the only compiler available on the test host is JDK 17. Referencing engine
classes from a normal source file therefore fails. This directory emits the
controller as bytecode instead: Spring's annotations and the platform's
`ManagementEndpoint` access-rule annotation are written directly, so the engine
scans the class exactly like any other controller and keeps enforcing its own
permission model.

Two things the generated class must carry:

1. a **no-argument constructor** — Spring fails to instantiate the bean otherwise;
2. interface static calls (for example `Map.of`) marked as **interface** methods,
   or the JVM throws `IncompatibleClassChangeError`.

## Verify

```bash
# generate and package (runtime-libs = /opt/datarag/lib from the running engine)
docker run --rm --network none -v $PWD/runtime-libs:/runtime-libs:ro -v $PWD:/src \
  dk.uino.cn/west/business/azuljdk:17.0.17 sh /src/generate.sh

docker build --network none --pull=false \
  --build-arg DATA_ENGINE_IMAGE=<engine image> -t datagov-fusion/data-engine:<tag> .

curl -H "tk: <platform token>" \
  http://<platform>/api/data-query/platform/fusion/ping
# {"component":"data-engine","ok":true}
```

The ping endpoint exists only to prove the mechanism; real endpoints replace it.
## Physical tables endpoint

`GET /api/data-query/platform/fusion/tables` lists the domain's PostgreSQL
tables and columns. `FusionTables` reaches the engine's configuration through
reflection (it cannot be imported at compile time), reads the plaintext
connection for the current domain, and returns the contract the governance
data-source page expects (`schema`, `tables[].columns[]`, `asOf`).

The controller field must be typed as the engine interface
(`Lio/ontomato/dataengine/service/BusinessConfigService;`) so Spring resolves it
by type; autowiring by bean name fails because the implementation bean is named
differently. Column sizes of 1,000,000 or more are sentinel values and are
omitted.