#!/usr/bin/env bash
# 打一个可交付的离线发布包：清单 + 镜像 tar + 校验和 + 安装说明。
#
# 现场最怕"包里的镜像和清单对不上"：这个脚本把镜像导出、校验和、清单放在同一个
# 目录里，最后整体打 tar.gz。--skip-images 只生成清单与说明，用于预演。
#
# 用法：
#   ./build_release_bundle.sh --version v4.4.0-fusion.1 \
#     --image ontoplato/data-gov-api:repo-20261209e \
#     --image ontoplato/fusion-sync-engine:repo-20261208 \
#     --ui-dist /data/.../ui-r118/ui/dist \
#     --migrations /data/.../backend/alembic/versions \
#     --out /data/release/bundle-v4.4.0-fusion.1 \
#     [--skip-images]
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
VERSION=""
OUT=""
UI_DIST=""
MIGRATIONS=""
IMAGES=()
SKIP_IMAGES=0

while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION=$2; shift 2 ;;
    --image) IMAGES+=("$2"); shift 2 ;;
    --ui-dist) UI_DIST=$2; shift 2 ;;
    --migrations) MIGRATIONS=$2; shift 2 ;;
    --out) OUT=$2; shift 2 ;;
    --skip-images) SKIP_IMAGES=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$VERSION" ] || { echo "--version 必填" >&2; exit 2; }
[ -n "$OUT" ] || { echo "--out 必填" >&2; exit 2; }

rm -rf "$OUT"
mkdir -p "$OUT/images"

manifest_args=(--version "$VERSION" --out "$OUT/manifest.json")
for image in "${IMAGES[@]}"; do manifest_args+=(--image "$image"); done
[ -n "$UI_DIST" ] && manifest_args+=(--ui-dist "$UI_DIST")
[ -n "$MIGRATIONS" ] && manifest_args+=(--migrations "$MIGRATIONS")

echo "== 1/4 生成清单"
python3 "$SCRIPT_DIR/release_manifest.py" "${manifest_args[@]}"

if [ "$SKIP_IMAGES" -eq 1 ]; then
  echo "== 2/4 跳过镜像导出（--skip-images）"
else
  echo "== 2/4 导出镜像"
  for image in "${IMAGES[@]}"; do
    file=$(echo "$image" | tr '/:' '__').tar
    echo "  - $image -> images/$file"
    docker save -o "$OUT/images/$file" "$image"
  done
fi

echo "== 3/4 安装说明"
cat > "$OUT/README.md" <<EOF
# DataGov × OntoPlato 融合发布包 $VERSION

## 内容

- \`manifest.json\`：版本、提交、镜像 id/digest、界面产物校验和、迁移脚本清单；
- \`images/\`：镜像 tar（\`docker load -i\` 导入）；
- \`SHA256SUMS\`：交付物校验和（\`sha256sum -c SHA256SUMS\`）；
- \`README.md\`：本文件。

## 安装

\`\`\`bash
sha256sum -c SHA256SUMS
for f in images/*.tar; do docker load -i "\$f"; done
# 按 manifest.json 里的镜像 tag 起服务；迁移按 migrations 顺序执行
\`\`\`

## 部署后

\`\`\`bash
./scripts/fusion/post_deploy.sh --platform-pg <pg> --env-file <平台.env> \\
  --domain-id <域> --governance-api http://127.0.0.1:18080 \\
  --network-check <宿主IP>:<数据库端口> --backend-container <后端容器>
\`\`\`

模型、网络、验收三步会一次跑完；任何一步失败都会在输出里指出原因。
EOF

echo "== 4/4 校验和"
( cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS )
echo "  $(wc -l < "$OUT/SHA256SUMS") 个文件已登记"

echo
echo "发布包已生成：$OUT"
echo "交付前请再跑一次：sha256sum -c $OUT/SHA256SUMS"
