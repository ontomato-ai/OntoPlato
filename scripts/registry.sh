#!/usr/bin/env bash
# Build, smoke-test and publish the OntoPlato images to GHCR. The GitHub workflow
# (.github/workflows/images.yml) only decides when and on which runner each step runs.
#
#   scripts/registry.sh guard           validate a release/rc tag shape, doc links, and branch ancestry
#   scripts/registry.sh build <arch>    build the final images for one architecture
#   scripts/registry.sh license <arch>  verify every image carries LICENSE/NOTICE and OCI labels
#   scripts/registry.sh smoke <arch>    start the whole stack from those images and probe the entry points
#   scripts/registry.sh push <arch>     push <build>-<arch> for every image; prints image=build lines
#   scripts/registry.sh index <file>    publish channel/version and <build> tags for the target arches
#                                       (<file> holds the image=build lines printed by push)
#
# Channels:
#   develop push / manual run      -> dev (linux/amd64 only)
#   v<major>.<minor>.<patch>-rc.<N> on release/* -> <version>, rc (amd64 + arm64)
#   v<major>.<minor>.<patch>        on main      -> <version>, latest (amd64 + arm64)
#   ci/** rehearsal                -> immutable <build> only (amd64 + arm64)
# Other v* tag shapes do not publish images.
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
  "data-gov-api ontoplato-data-gov-api ontoplato-data-gov-api"
  "sync-engine ontoplato-sync-engine ontoplato-sync-engine"
)

cd "$(dirname "$0")/.."
RETRY=(bash scripts/ci-retry-ghcr.sh)

require_arch() {
  case "${1:-}" in amd64 | arm64) ;; *) echo "architecture must be amd64 or arm64" >&2; exit 2 ;; esac
}

tag_kind() {
  local name=${1:-}
  if [[ "$name" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then echo release
  elif [[ "$name" =~ ^v[0-9]+\.[0-9]+\.[0-9]+-rc\.[0-9]+$ ]]; then echo rc
  else echo unsupported
  fi
}

verify_tag_branch() {
  local kind=$1 target=${2:-HEAD} sha ref found=0
  sha=$(git rev-parse "${target}^{commit}")
  case "$kind" in
    release)
      if ! git rev-parse --verify --quiet refs/remotes/origin/main >/dev/null; then
        echo "cannot verify release tag ${GITHUB_REF_NAME:-}: missing refs/remotes/origin/main" >&2
        return 1
      fi
      if ! git merge-base --is-ancestor "$sha" refs/remotes/origin/main; then
        echo "release tag ${GITHUB_REF_NAME:-} ($sha) must point to a commit on origin/main" >&2
        return 1
      fi
      ;;
    rc)
      while IFS= read -r ref; do
        [ -n "$ref" ] || continue
        if git merge-base --is-ancestor "$sha" "$ref"; then
          found=1
          break
        fi
      done < <(git for-each-ref --format='%(refname)' refs/remotes/origin/release/)
      if [ "$found" != 1 ]; then
        echo "rc tag ${GITHUB_REF_NAME:-} ($sha) must point to a commit on an origin/release/* branch" >&2
        return 1
      fi
      ;;
    *)
      echo "unsupported tag kind: $kind" >&2
      return 1
      ;;
  esac
}

guard() {
  local name=${GITHUB_REF_NAME:-} kind
  if [ "${GITHUB_REF_TYPE:-}" != tag ]; then
    echo "guard only runs for tag refs" >&2
    return 1
  fi
  kind=$(tag_kind "$name")
  if [ "$kind" = unsupported ]; then
    echo "tag $name does not match v<major>.<minor>.<patch> or v<major>.<minor>.<patch>-rc.<N>; skipping image build and publish"
    if [ -n "${GITHUB_OUTPUT:-}" ]; then
      printf 'publish=false\nkind=unsupported\n' >> "$GITHUB_OUTPUT"
    fi
    echo "CI_TAG_GUARD=skipped tag=$name"
    return 0
  fi
  if grep -rnE 'github\.com/ontomato-ai/(Ontomato|OntoPlato)/(blob|tree)/develop/' docs; then
    echo "docs still link to develop" >&2
    return 1
  fi
  verify_tag_branch "$kind" HEAD || return 1
  if [ -n "${GITHUB_OUTPUT:-}" ]; then
    printf 'publish=true\nkind=%s\n' "$kind" >> "$GITHUB_OUTPUT"
  fi
  echo "CI_TAG_GUARD=passed kind=$kind tag=$name"
}

publish_tags() {
  local ref_type=${GITHUB_REF_TYPE:-} ref_name=${GITHUB_REF_NAME:-} kind version
  if [ "$ref_type" = tag ]; then
    kind=$(tag_kind "$ref_name") || return 1
    case "$kind" in
      release)
        verify_tag_branch release HEAD || return 1
        version=${ref_name#v}
        printf '%s\n%s\n' "$version" latest
        ;;
      rc)
        verify_tag_branch rc HEAD || return 1
        version=${ref_name#v}
        printf '%s\n%s\n' "$version" rc
        ;;
      *)
        echo "tag $ref_name does not match v<major>.<minor>.<patch> or v<major>.<minor>.<patch>-rc.<N>; refusing to publish" >&2
        return 1
        ;;
    esac
  elif [ "$ref_name" = develop ]; then
    printf '%s\n' dev
  elif [[ "$ref_name" == ci/* ]]; then
    :
  else
    echo "only develop, ci/**, v<major>.<minor>.<patch> and v<major>.<minor>.<patch>-rc.<N> publish" >&2
    return 1
  fi
}

publish_arches() {
  local ref_type=${GITHUB_REF_TYPE:-} ref_name=${GITHUB_REF_NAME:-}
  if [ "$ref_type" = branch ] && [ "$ref_name" = develop ]; then
    printf '%s\n' amd64
  else
    printf '%s\n' "${ARCHES[@]}"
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
    -c 'rm -rf /w/backend_data /w/frontend_data /w/agent_runtime_data /w/agent_runtime_engines' || true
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
COMPOSE_FILE=docker-compose.yml:docker-compose.site-engines.yml
COMPOSE_PROFILES=praxis
PRAXIS_DOMAIN_ID=registry-smoke
COMPOSE_PROJECT_NAME=ontoplato-registry-smoke
PORT=$SMOKE_PORT
POSTGRES_PORT=5990
PRAXIS_PORT=18690
EOF
  cat > "$SMOKE_DIR/docker-compose.site-engines.yml" <<'EOF'
services:
  agent-runtime:
    volumes:
      - ./agent_runtime_engines:/usr/local/lib/ontoplato-engines:ro,z
EOF
  (cd "$SMOKE_DIR" && python3 prepare-env.py .env)
  mkdir -p "$SMOKE_DIR/agent_runtime_engines"
  chmod 0755 "$SMOKE_DIR/agent_runtime_engines"
  printf 'site-engine' > "$SMOKE_DIR/agent_runtime_engines/probe"
  chmod 0444 "$SMOKE_DIR/agent_runtime_engines/probe"
  (cd "$SMOKE_DIR" && docker compose pull postgres)
  (cd "$SMOKE_DIR" && python3 -B prepare-env.py .env --sandbox-preflight)
  if ! (cd "$SMOKE_DIR" && docker compose up -d --wait --wait-timeout 600); then
    (cd "$SMOKE_DIR" && docker compose ps -a && docker compose logs --tail 200) || true
    exit 1
  fi
  (cd "$SMOKE_DIR" && docker compose exec -T -e PREFLIGHT_SITE_ENGINE_FILE=/usr/local/lib/ontoplato-engines/probe agent-runtime node --import tsx /usr/local/lib/ontomato-sandbox/preflight.mjs)
  (cd "$SMOKE_DIR" && docker compose exec -T praxis node -e "Promise.all([fetch('http://127.0.0.1:18600/health').then(async r=>{const body=await r.json();if(!r.ok||!body.ok||!Array.isArray(body.domains)||!body.domains.includes('registry-smoke'))throw new Error(JSON.stringify(body));return body;}),fetch('http://127.0.0.1:18600/runs').then(async r=>{if(r.status!==401)throw new Error('expected 401 on unauthenticated /runs, got '+r.status+': '+await r.text());return r.status;})]).then(([health,runsStatus])=>console.log(JSON.stringify({health,unauthenticatedRunsStatus:runsStatus})))")
  for path in / /api/health /ontology-manager/ /api/data-query/health; do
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
  # Smoke-verify the two optional Data Governance images can import and serve their entrypoints
  # without pulling up the full governance database/worker stack in CI.
  docker run --rm --platform "linux/$arch" --entrypoint python \
    "ontoplato-data-gov-api:deploy-$arch" -c \
    "import asyncio, os; from pathlib import Path; from types import SimpleNamespace; import app.main, services.execution_supervisor; from app.api.fusion_static import serve_governance_ui, serve_sync_ui; root = Path(os.environ['DATAGOV_UI_DIST']); assert (root / 'index.html').is_file() and (root / 'sync' / 'index.html').is_file(); assert any('/apps/app-datagov-workbench/api' in p.read_text(errors='ignore') for p in (root / 'assets').glob('*.js')); assert any('/apps/app-datagov-workbench/api' in p.read_text(errors='ignore') for p in (root / 'sync' / 'assets').glob('*.js')); resp = asyncio.run(serve_governance_ui(SimpleNamespace(query_params={'datagovSession': 'smoke_token_1234567890'}), 'index.html')); assert b'smoke_token_1234567890' in resp.body; sync_resp = asyncio.run(serve_sync_ui(SimpleNamespace(query_params={}), 'start')); assert sync_resp.status_code == 200"
  docker run --rm --platform "linux/$arch" \
    "ontoplato-sync-engine:deploy-$arch" python -c \
    "from pathlib import Path; import app.main, app.worker; assert Path('/app/plugin_templates').is_dir()"
  echo "CI_SMOKE_RESULT=passed arch=$arch"
}

push() {
  local arch=$1 entry local_name image build
  local -a tags=() builds=()
  for entry in "${IMAGES[@]}"; do
    read -r _ local_name image <<< "$entry"
    build=$(docker image inspect --format '{{index .Config.Labels "io.ontomato.build"}}' "$local_name:deploy-$arch")
    docker tag "$local_name:deploy-$arch" "$REGISTRY/$image:$build-$arch"
    tags+=("$REGISTRY/$image:$build-$arch")
    builds+=("$image=$build")
  done
  printf '%s\n' "${tags[@]}" | xargs -n 1 -P 3 "${RETRY[@]}" docker push --quiet >&2
  printf '%s\n' "${builds[@]}"
}

index() {
  # Two passes so a partial publish never leaves a mixed set: first every image gets its
  # immutable <build> tag (contains "-ci", so registry mirrors excluding CI build tags
  # ignore it); only then the moving/version tags (dev for develop, <version> plus rc for
  # release/* RC tags, or <version> plus latest for main release tags) move for all
  # images within seconds. develop publishes linux/amd64 only; release/RC tags and ci/**
  # rehearsals combine both amd64 and arm64.
  local builds=${1:?needs the image=build lines from push} tag_lines arch_lines image build arch tag sources moving arches
  tag_lines=$(publish_tags)
  arch_lines=$(publish_arches)
  moving=()
  while IFS= read -r tag; do
    [ -n "$tag" ] || continue
    moving+=("$tag")
  done <<< "$tag_lines"
  arches=()
  while IFS= read -r arch; do
    [ -n "$arch" ] || continue
    arches+=("$arch")
  done <<< "$arch_lines"
  while IFS='=' read -r image build; do
    [ -n "$image" ] || continue
    sources=()
    for arch in "${arches[@]}"; do sources+=("$REGISTRY/$image:$build-$arch"); done
    # The per-architecture images are Docker manifests, so a multi-arch list cannot carry
    # OCI annotations; source and licenses come from each image's OCI labels.
    "${RETRY[@]}" docker buildx imagetools create -t "$REGISTRY/$image:$build" "${sources[@]}"
  done < "$builds"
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
  guard) guard ;;
  build | license | smoke | push) require_arch "${2:-}"; "$1" "$2" ;;
  index) index "${2:-}" ;;
  *) echo "usage: $0 guard | build|license|smoke|push <amd64|arm64> | index <builds-file>" >&2; exit 2 ;;
esac
