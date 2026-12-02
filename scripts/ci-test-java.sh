#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
repo_root=$PWD
jdk_image=$(sed -n 's/^ARG JDK_IMAGE=//p' "$repo_root/docker/data-engine/Dockerfile")
maven_cache="$repo_root/.build/ci-test/maven"
mkdir -p "$maven_cache"

# App, identity, and upgrade tests share one disposable PostgreSQL database.
# -am compiles dependencies without running external integration tests from other modules.
java_tests=$(find apps/data-engine/src/test/java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/upgrade \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/authorization/EntryDependencyPublicationTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/PlatformIdentityIntegrationTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/MemberDirectoryCountTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/OrganizationTransactionTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/RoleCapabilityGrantTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/controller/DomainConfigControllerTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/impl/DomainDeletionPostgresTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/DomainDataTableGuardTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/DomainConfigImportServicePostgresTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/RoleAndPolicyStoredValidationTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/core/utils/EnterpriseAuthCryptoTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/core/utils/ProductionLoginCipherTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/impl/SuperAdminSeedTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/sys/panel/GovernancePanelCopyAndHelperTest.java \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/service/identityplugin \
  packages/data-engine-enterprise/src/test/java/io/ontomato/dataengine/config/ManagementRequestAccessTest.java -type f \
  \( -name 'Test*.java' -o -name '*Test.java' -o -name '*Tests.java' -o -name '*TestCase.java' \) |
  sed 's|^.*src/test/java/||; s|/|.|g; s|\.java$||' | paste -sd, -)

# Start a disposable pgvector container; the JDK container shares its loopback network.
postgres=$(docker run --detach --rm "$@" \
  -e POSTGRES_USER=ontomato -e POSTGRES_PASSWORD=ontomato -e POSTGRES_DB=ontomato \
  pgvector/pgvector:pg18)
trap 'docker rm -f "$postgres" >/dev/null' EXIT
for attempt in {1..20}; do
  if docker exec "$postgres" pg_isready -q -h 127.0.0.1 -U ontomato -d ontomato; then
    break
  fi
  if [ "$attempt" -eq 20 ]; then
    docker logs "$postgres" >&2
    exit 1
  fi
  sleep 2
done

# Use public Maven Central mirror settings.
docker run --rm "$@" \
  --user "$(id -u):$(id -g)" \
  --network "container:$postgres" \
  --env MAVEN_USER_HOME="$maven_cache" \
  --env MVNW_REPOURL="$(cat "$repo_root/.github/maven-wrapper-repo-url")" \
  --env ONTOMATO_TEST_POSTGRES_URL=jdbc:postgresql://127.0.0.1:5432/ontomato \
  --env ONTOMATO_TEST_POSTGRES_USER=ontomato \
  --env ONTOMATO_TEST_POSTGRES_PASSWORD=ontomato \
  --env STARTUP_TEST_DATABASE_URL=postgres://ontomato:ontomato@127.0.0.1:5432/ontomato \
  --volume "$repo_root:$repo_root" \
  --workdir "$repo_root" \
  "$jdk_image" ./mvnw -B -ntp \
  -gs .github/maven-settings.xml \
  -Dmaven.repo.local="$maven_cache/repository" \
  -pl apps/data-engine -am -Dtest="${java_tests:?No Java tests found}" \
  -Dsurefire.failIfNoSpecifiedTests=false test
