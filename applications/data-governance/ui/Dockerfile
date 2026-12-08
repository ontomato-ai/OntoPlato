# ============================================================
# 智能数据治理平台 - 前端 Dockerfile
# 多阶段构建：
#   Stage 1: Node 18 构建 Vue 3 应用
#   Stage 2: Nginx Alpine 提供静态文件服务 + API 反向代理
# ============================================================

# ──── Stage 1: 构建阶段 ────
FROM node:18-alpine AS builder

WORKDIR /app
ARG NPM_REGISTRY=
ARG VITE_APP_TIME_ZONE=Asia/Shanghai
ARG VITE_DATAGOV_SHELL=
ARG VITE_DATAGOV_BASE_PATH=/
ENV NODE_OPTIONS=--max-old-space-size=6144 \
    TZ=Asia/Shanghai \
    VITE_APP_TIME_ZONE=${VITE_APP_TIME_ZONE} \
    VITE_DATAGOV_SHELL=${VITE_DATAGOV_SHELL} \
    VITE_DATAGOV_BASE_PATH=${VITE_DATAGOV_BASE_PATH}

# 安装依赖（利用 Docker 层缓存）
COPY package.json package-lock.json* ./
RUN --mount=type=cache,target=/root/.npm \
    if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && (npm ci --legacy-peer-deps --silent 2>/dev/null || npm install --legacy-peer-deps --silent)

# 复制源码并构建
COPY . .
# @vue-office/excel bundles SheetJS with a Windows file URL fallback used in
# MHTML Content-Location metadata. Normalize it so release assets contain no
# host-style Windows path even though it is not a browser resource URL.
RUN npm run build \
    && find dist -type f -name '*.js' -exec sed -i 's#file:///C:/SheetJS/#/SheetJS/#g' {} + \
    && ! grep -Rqs 'file:///C:/SheetJS/' dist

# ──── Stage 2: 运行阶段（非 root）───
# 钉住 nginx 版本：nginx:alpine 的浮动标签在 1.31.5 起改用 pwrite 写 pid 文件，
# 在 CentOS 7 (kernel 3.10) 的默认 seccomp 下返回 EPERM，导致前端崩溃重启。
FROM nginx:1.31.2-alpine

RUN apk add --no-cache tzdata
ENV TZ=Asia/Shanghai

# 复制构建产物
COPY --from=builder /app/dist /usr/share/nginx/html

# 复制 Nginx 配置
COPY docker/nginx.conf /etc/nginx/nginx.conf

# 设置非 root 用户可写的目录
RUN chown -R nginx:nginx /usr/share/nginx/html \
    && chown -R nginx:nginx /var/cache/nginx \
    && chown -R nginx:nginx /var/run \
    && mkdir -p /var/log/nginx && chown -R nginx:nginx /var/log/nginx

USER nginx

EXPOSE 8080

CMD ["nginx", "-g", "daemon off;"]
