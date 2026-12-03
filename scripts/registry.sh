#!/usr/bin/env bash
# Build, smoke-test and publish the OntoPlato images to GHCR. The GitHub workflow
# (.github/workflows/images.yml) only decides when and on which runner each step runs.
#
#   scripts/registry.sh build <arch>    build the five final images for one architecture
#   scripts/registry.sh license <arch>  verify every image carries LICENSE/NOTICE and OCI labels
#   scripts/registry.sh smoke <arch>    start the whole stack from those images and probe the entry points
#   scripts/registry.sh push <arch>     push <build>-<arch> for every image; prints image=build lines
#   scripts/registry.sh index <file>    combine both architectures into <version> and <build> tags
#                                       (<file> holds the image=build lines printed by push)
#
# Versions: stable v<major>.<minor>.<patch> tag -> <version> plus latest;
# prerelease v* tag -> <version> (plus unnumbered alias if numbered, never latest);
# develop -> edge.
# Runs from the repository root: the public quick-start files are in deploy/.
set -euo pipefail

REGISTRY=${REGISTRY:-ghcr.io/ontomato-ai}
SOURCE_URL=https://github.com/ontomato-ai/OntoPlato
LICENSE_ID=LicenseRef-OntoPlato
ARCHES=(amd64 arm64)
# make target -> local build name -> published image name
IMAGES=(
  "workbench workbench ontoplato-workbench"
  "data-engine data-engine ontoplato-data-engine"
  "agent-runtime ontomato-agent-runtime ontoplato-agent-runtime"
  "gateway ontomato-gateway ontoplato-gateway"
  "praxis ontomato-praxis ontoplato-praxis"
)

cd "$(dirname "$0")/.."
RETRY=(bash scripts/ci-retry-ghcr.sh)

require_arch() {
  case "${1:-}" in amd64 | arm64) ;; *) echo "architecture must be amd64 or arm64" >&2; exit 2 ;; esac
}

publish_version() {
  if [ "${GITHUB_REF_TYPE:-}" = tag ]; then echo "${GITHUB_REF_NAME#v}"
  elif [ "${GITHUB_REF_NAME:-}" = develop ]; then echo edge
  elif [[ "${GITHUB_REF_NAME:-}" == ci/* ]]; then echo ""  # rehearsal: build tags only
  else echo "only develop, ci/** and v* tags publish" >&2; return 1
  fi
}

build() {
  local arch=$1 entry target
  for entry in "${IMAGES[@]}"; do
    read -r target _ _ <<< "$entry"
    if [ -n "${BUILD_CACHE_REPO:-}" ]; then
      BUILD_CACHE_REF="${BUILD_CACHE_REPO}:${target}-${arch}" "${RETRY[@]}" make "$target" ARCH="$arch"
    else
      make "$target" ARCH="$arch"
    fi
  done
}

# Verify every built image carries this distribution's LICENSE/NOTICE and OCI labels
# directly from its own cached Dockerfile layers (without stacking an uncached layer).
license() {
  local arch=$1 entry local_name ref licenses_label source_label cid tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN
  for entry in "${IMAGES[@]}"; do
    read -r _ local_name _ <<< "$entry"
    ref="$local_name:deploy-$arch"
    licenses_label=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.licenses"}}' "$ref")
    source_label=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.source"}}' "$ref")
    if [ "$licenses_label" != "$LICENSE_ID" ] || [ "$source_label" != "$SOURCE_URL" ]; then
      echo "$ref has unexpected OCI labels: licenses=$licenses_label source=$source_label" >&2
      return 1
    fi
    rm -f "$tmp/LICENSE" "$tmp/NOTICE"
    cid=$(docker create --platform "linux/$arch" "$ref")
    if ! docker cp "$cid:/licenses/LICENSE" "$tmp/LICENSE" >/dev/null 2>&1 \
      || ! docker cp "$cid:/licenses/NOTICE" "$tmp/NOTICE" >/dev/null 2>&1 \
      || ! cmp -s LICENSE "$tmp/LICENSE" \
      || ! cmp -s NOTICE "$tmp/NOTICE"; then
      docker rm -f "$cid" >/dev/null 2>&1 || true
      echo "$ref is missing matching /licenses/LICENSE or /licenses/NOTICE" >&2
      return 1
    fi
    docker rm -f "$cid" >/dev/null 2>&1 || true
  done
}

SMOKE_DIR=.build/registry-smoke
SMOKE_PORT=3990

smoke_cleanup() {
  [ -d "$SMOKE_DIR" ] || return 0
  (cd "$SMOKE_DIR" && docker compose down -v --remove-orphans) || true
  # Containers write the mounted data directories as root.
  docker run --rm --entrypoint sh -v "$PWD/$SMOKE_DIR:/w" "workbench:deploy-$1" \
    -c 'rm -rf /w/backend_data /w/frontend_data /w/agent_runtime_data' || true
  rm -rf "$SMOKE_DIR"
}

smoke() {
  local arch=$1 path url attempt
  smoke_cleanup "$arch"
  mkdir -p "$SMOKE_DIR"
  # Expand the architecture now: the EXIT trap runs after this function's locals are gone.
  trap "smoke_cleanup $arch" EXIT
  cp -RL deploy/docker-compose.yml deploy/initdb.sh deploy/prepare-env.py deploy/runtime_policy.py "$SMOKE_DIR"/
  cp deploy/.env.example "$SMOKE_DIR/.env"
  cat >> "$SMOKE_DIR/.env" << EOF
ARCH=$arch
ONTOMATO_VERSION=deploy-$arch
POSTGRES_PASSWORD=registry-smoke-password
ONTOMATO_MODEL_RUNTIME_TOKEN=registry-smoke-runtime-token
ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=registry-smoke-superadmin-password
PUBLIC_HOST=127.0.0.1
WORKBENCH_IMAGE=workbench:deploy-$arch
DATA_ENGINE_IMAGE=data-engine:deploy-$arch
AGENT_RUNTIME_IMAGE=ontomato-agent-runtime:deploy-$arch
GATEWAY_IMAGE=ontomato-gateway:deploy-$arch
PRAXIS_IMAGE=ontomato-praxis:deploy-$arch
COMPOSE_PROFILES=praxis
PRAXIS_DOMAIN_ID=registry-smoke
COMPOSE_PROJECT_NAME=ontoplato-registry-smoke
PORT=$SMOKE_PORT
POSTGRES_PORT=5990
PRAXIS_PORT=18690
EOF
  (cd "$SMOKE_DIR" && python3 prepare-env.py .env)
  (cd "$SMOKE_DIR" && docker compose pull postgres)
  (cd "$SMOKE_DIR" && python3 -B prepare-env.py .env --sandbox-preflight)
  if ! (cd "$SMOKE_DIR" && docker compose up -d --wait --wait-timeout 600); then
    (cd "$SMOKE_DIR" && docker compose ps -a && docker compose logs --tail 200) || true
    exit 1
  fi
  (cd "$SMOKE_DIR" && docker compose exec -T praxis node -e "Promise.all([fetch('http://127.0.0.1:18600/health').then(async r=>{const body=await r.json();if(!r.ok||!body.ok||!Array.isArray(body.domains)||!body.domains.includes('registry-smoke'))throw new Error(JSON.stringify(body));return body;}),fetch('http://127.0.0.1:18600/runs').then(async r=>{if(r.status!==401)throw new Error('expected 401 on unauthenticated /runs, got '+r.status+': '+await r.text());return r.status;})]).then(([health,runsStatus])=>console.log(JSON.stringify({health,unauthenticatedRunsStatus:runsStatus})))")
  for path in / /ontology-manager/ /api/data-query/health; do
    url="http://127.0.0.1:$SMOKE_PORT$path"
    for attempt in $(seq 40); do
      if curl --fail --silent --show-error --output /dev/null "$url"; then break; fi
      if [ "$attempt" -eq 40 ]; then
        echo "entry point $url did not answer within two minutes" >&2
        (cd "$SMOKE_DIR" && docker compose logs --tail 80) || true
        exit 1
      fi
      sleep 3
    done
  done
  echo "CI_SMOKE_RESULT=passed arch=$arch"
}

push() {
  local arch=$1 entry local_name image build
  for entry in "${IMAGES[@]}"; do
    read -r _ local_name image <<< "$entry"
    build=$(docker image inspect --format '{{index .Config.Labels "io.ontomato.build"}}' "$local_name:deploy-$arch")
    docker tag "$local_name:deploy-$arch" "$REGISTRY/$image:$build-$arch"
    "${RETRY[@]}" docker push --quiet "$REGISTRY/$image:$build-$arch" > /dev/null
    echo "$image=$build"
  done
}

index() {
  # Two passes so a partial publish never leaves a mixed set: first every image gets its
  # immutable <build> multi-arch tag (contains "-", so registry mirrors that skip "*-*"
  # ignore it); only then the moving tags (edge, <version> plus latest for stable releases,
  # or <version> plus its unnumbered alias for numbered prereleases) move for all five
  # images within seconds.
  local builds=${1:?needs the image=build lines from push} version image build arch tag sources moving
  version=$(publish_version)
  while IFS='=' read -r image build; do
    [ -n "$image" ] || continue
    sources=()
    for arch in "${ARCHES[@]}"; do sources+=("$REGISTRY/$image:$build-$arch"); done
    # The per-architecture images are Docker manifests, so the list cannot carry OCI
    # annotations; source and licenses come from each image's OCI labels.
    "${RETRY[@]}" docker buildx imagetools create -t "$REGISTRY/$image:$build" "${sources[@]}"
  done < "$builds"
  moving=()
  [ -z "$version" ] || moving+=("$version")
  if [ "${GITHUB_REF_TYPE:-}" = tag ]; then
    # Only formal stable semver tags (v<major>.<minor>.<patch>) move latest.
    # Prerelease tags (e.g. -preview.1, -rc.1, -alpha.1, -beta.1) never update latest;
    # numbered prereleases still move their unnumbered alias (e.g. 5.1.0-rc) because
    # git tags in this public repo never move while the image alias does.
    if [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      moving+=(latest)
    elif [[ "$version" =~ ^([0-9]+\.[0-9]+\.[0-9]+-[A-Za-z]+)\.[0-9]+$ ]]; then
      moving+=("${BASH_REMATCH[1]}")
    fi
  fi
  while IFS='=' read -r image build; do
    [ -n "$image" ] || continue
    for tag in ${moving[@]+"${moving[@]}"}; do
      "${RETRY[@]}" docker buildx imagetools create -t "$REGISTRY/$image:$tag" "$REGISTRY/$image:$build"
    done
    if [ "${#moving[@]}" -eq 0 ]; then echo "CI_PUBLISH_RESULT=rehearsed image=$image tags=$build"
    else echo "CI_PUBLISH_RESULT=published image=$image tags=$(IFS=,; echo "${moving[*]}"),$build"; fi
  done < "$builds"
}

case "${1:-}" in
  build | license | smoke | push) require_arch "${2:-}"; "$1" "$2" ;;
  index) index "${2:-}" ;;
  *) echo "usage: $0 build|license|smoke|push <amd64|arm64> | index <builds-file>" >&2; exit 2 ;;
esac
