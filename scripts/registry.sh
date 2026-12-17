#!/usr/bin/env bash
# Build, smoke-test and publish the OntoPlato images to GHCR. The GitHub workflow
# (.github/workflows/images.yml) only decides when and on which runner each step runs.
#
#   scripts/registry.sh guard           validate a release/rc tag shape, doc links, and branch ancestry
#   scripts/registry.sh build <arch>    build the final images for one architecture
#   scripts/registry.sh license <arch>  verify every image carries LICENSE/NOTICE and OCI labels
#   scripts/registry.sh smoke <arch>    start the whole stack from those images and probe the entry points
#   scripts/registry.sh push <arch>     push <build>-<arch> for every image; prints image=build lines
#   scripts/registry.sh index           publish from push output on stdin, or promote the final RC
#
# Channels:
#   develop push / manual run      -> dev (linux/amd64 only)
#   v<major>.<minor>.<patch>-rc.<N> on release/* -> <version>, rc (amd64 + arm64)
#   v<major>.<minor>.<patch>        on main      -> <version>, latest from the final RC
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
      printf 'kind=unsupported\n' >> "$GITHUB_OUTPUT"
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
    printf 'kind=%s\n' "$kind" >> "$GITHUB_OUTPUT"
  fi
  echo "CI_TAG_GUARD=passed kind=$kind tag=$name"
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

# Select the last numbered candidate for this version, never the floating rc tag
# or an older candidate that happens to match the release commit.
last_rc() {
  local tag
  for tag in $(git tag --sort=-version:refname --list "$GITHUB_REF_NAME-rc.*"); do
    [ "$(tag_kind "$tag")" = rc ] || continue
    if [ "$(git rev-parse "refs/tags/$tag^{commit}")" != "$(git rev-parse HEAD)" ]; then
      echo "$tag and $GITHUB_REF_NAME must point to the same commit" >&2
      return 1
    fi
    verify_tag_branch rc HEAD || return 1
    echo "${tag#v}"
    return
  done
  echo "No release candidate found for $GITHUB_REF_NAME" >&2
  return 1
}

index() {
  local name=$GITHUB_REF_NAME kind version candidate entry image build tag arch i digest metadata stamp
  local -a arches=("${ARCHES[@]}") tags=() images=() sources=() inputs=()
  case "$GITHUB_REF_TYPE:$name" in
    branch:develop) arches=(amd64); tags=(dev) ;;
    branch:ci/*) ;;
    tag:*)
      kind=$(tag_kind "$name")
      verify_tag_branch "$kind" HEAD
      version=${name#v}
      if [ "$kind" = release ]; then
        candidate=$(last_rc)
        tags=("$version" latest)
      else
        tags=("$version" rc)
      fi
      ;;
    *) echo "Refusing to publish $name" >&2; return 1 ;;
  esac

  # Resolve every index before publishing any version or channel tag.
  if [ "${candidate:-}" ]; then
    local rev first second other_build
    rev=$(git rev-parse HEAD)
    for entry in "${IMAGES[@]}"; do
      read -r _ _ image <<< "$entry"
      # Go templates iterate string keys in order. Read the digest and both
      # platform build IDs in one registry inspection.
      metadata=$(docker buildx imagetools inspect --format \
        '{{.Manifest.Digest}} {{range $arch, $cfg := .Image}}{{$arch}} {{index $cfg.Config.Labels "io.ontomato.build"}} {{end}}' \
        "$REGISTRY/$image:$candidate")
      read -r digest first build second other_build <<< "$metadata"
      if [[ "$digest" != sha256:* || "$first $second" != "linux/amd64 linux/arm64" || "$build" != "$other_build" ]]; then
        echo "Missing or inconsistent dual-architecture index for $image:$candidate" >&2
        return 1
      fi
      if [[ "$build" != "$version-ci"*"-g${rev:0:12}" || "$build" != "${stamp:-$build}" ]]; then
        echo "Unexpected build $build for $image:$candidate at $rev" >&2
        return 1
      fi
      stamp=$build
      images+=("$image")
      sources+=("$REGISTRY/$image@$digest")
    done
  else
    while IFS='=' read -r image build; do
      [ -n "$image" ] || continue
      inputs=()
      for arch in "${arches[@]}"; do inputs+=("$REGISTRY/$image:$build-$arch"); done
      "${RETRY[@]}" docker buildx imagetools create -t "$REGISTRY/$image:$build" "${inputs[@]}"
      images+=("$image")
      sources+=("$REGISTRY/$image:$build")
      if [ "${#tags[@]}" -eq 0 ]; then echo "CI_PUBLISH_RESULT=rehearsed image=$image tags=$build"; fi
    done
  fi

  # Publish the full set of fixed versions before moving a channel.
  for tag in ${tags[@]+"${tags[@]}"}; do
    for i in "${!images[@]}"; do
      "${RETRY[@]}" docker buildx imagetools create -t "$REGISTRY/${images[i]}:$tag" "${sources[i]}"
    done
  done
  if [ "${#tags[@]}" -gt 0 ]; then
    for i in "${!images[@]}"; do
      echo "CI_PUBLISH_RESULT=published image=${images[i]} tags=$(IFS=,; echo "${tags[*]}"),${candidate:-${sources[i]##*:}}"
    done
  fi
}

case "${1:-}" in
  guard) guard ;;
  build | license | smoke | push) require_arch "${2:-}"; "$1" "$2" ;;
  index) index ;;
  *) echo "usage: $0 guard | build|license|smoke|push <amd64|arm64> | index" >&2; exit 2 ;;
esac
