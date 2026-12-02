#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
repo_root=$PWD
jdk_image=$(sed -n 's/^ARG JDK_IMAGE=//p' "$repo_root/docker/data-engine/Dockerfile")
maven_cache="$repo_root/.build/ci-test/maven"
mkdir -p "$maven_cache"

# App, identity, and upgrade tests share one disposable PostgreSQL database.
app_tests=apps/data-engine/src/test/java/io/ontomato/dataengine
core_tests=packages/data-engine-core/src/test/java/io/ontomato/dataengine
# The merged module moves shared fixtures to the app test tree. Keep this suite's scope
# on its existing app, identity, and upgrade checks.
# -am compiles dependencies without running external integration tests from other modules.
java_tests=$(find \
  "$app_tests/dao" \
  "$app_tests/dataAdapter" \
  "$app_tests/service/impl" \
  "$app_tests/upgrade" \
  "$app_tests/service/authorization/EntryDependencyPublicationTest.java" \
  "$app_tests/service/sys/PlatformIdentityIntegrationTest.java" \
  "$core_tests/service/sys/impl/MemberDirectoryCountTest.java" \
  "$app_tests/service/sys/impl/OrganizationTransactionTest.java" \
  "$core_tests/service/sys/impl/RoleCapabilityGrantTest.java" \
  "$core_tests/controller/DomainConfigControllerTest.java" \
  "$core_tests/service/sys/impl/DomainDataTableGuardTest.java" \
  "$app_tests/service/sys/impl/DomainConfigImportServicePostgresTest.java" \
  "$core_tests/service/sys/impl/RoleAndPolicyStoredValidationTest.java" \
  "$app_tests/core/utils/AuthCryptoTest.java" \
  "$app_tests/core/utils/ProductionLoginCipherTest.java" \
  "$app_tests/service/sys/impl/SuperAdminSeedTest.java" \
  "$app_tests/service/sys/panel/GovernancePanelCopyAndHelperTest.java" \
  "$app_tests/service/identityplugin" \
  "$core_tests/config/ManagementRequestAccessTest.java" -type f \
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
