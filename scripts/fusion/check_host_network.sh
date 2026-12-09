#!/usr/bin/env bash
# 部署前网络体检：把"装到客户现场连不上数据库"这类问题在上线前暴露出来。
#
# 在 175 上真实踩过的两类问题：
#   1. 容器访问宿主机端口被防火墙尾部 REJECT（pymysql 报 2003，看起来像数据库挂了）；
#   2. 容器访问宿主机之外的网络被 FORWARD 尾部 REJECT（外部数据库全部不可达）。
#
# 用法（在宿主机上执行，需要 root 与 docker 权限）：
#   DOCKER_HOST=unix:///run/ontomato419-docker/docker.sock \
#   ./check_host_network.sh --host-ip 10.203.1.175 \
#     --backend-container datagov-4410-backend-1 \
#     --host-port 23306 --host-port 18080 \
#     [--external-host 10.10.1.20 --external-port 5432]
#
# 退出码 0 = 全部通过；1 = 有失败项。
set -uo pipefail

HOST_IP=""
BACKEND=""
HOST_PORTS=()
EXT_HOST=""
EXT_PORT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --host-ip) HOST_IP=$2; shift 2 ;;
    --backend-container) BACKEND=$2; shift 2 ;;
    --host-port) HOST_PORTS+=("$2"); shift 2 ;;
    --external-host) EXT_HOST=$2; shift 2 ;;
    --external-port) EXT_PORT=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$HOST_IP" ] || { echo "--host-ip 必填" >&2; exit 2; }
[ -n "$BACKEND" ] || { echo "--backend-container 必填" >&2; exit 2; }

DOCKER=${DOCKER_BIN:-docker}
fails=0
ok()   { echo "  ✓ $*"; }
bad()  { echo "  ✗ $*"; fails=$((fails + 1)); }
warn() { echo "  ! $*"; }

can_connect() {
  local host=$1 port=$2
  $DOCKER exec "$BACKEND" python -c '
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
s = socket.socket(); s.settimeout(4)
try:
    s.connect((host, port)); print("open")
except Exception as exc:
    print("closed:%s" % exc)
finally:
    s.close()
' "$host" "$port" 2>&1 | tr -d '\r'
}

echo "== 1. 宿主防火墙策略"
policy=$(iptables -S INPUT 2>/dev/null | head -1)
echo "  INPUT 默认策略：${policy:-未知（没有 iptables 或无权限）}"
if iptables -S INPUT 2>/dev/null | tail -3 | grep -q REJECT; then
  warn "INPUT 链末尾有 REJECT：容器访问宿主端口需要逐条显式放行"
else
  ok "INPUT 链没有兜底 REJECT"
fi
if iptables -S FORWARD 2>/dev/null | tail -3 | grep -q REJECT; then
  warn "FORWARD 链末尾有 REJECT：容器访问宿主机之外的网络默认被拒"
else
  ok "FORWARD 链没有兜底 REJECT"
fi

echo "== 2. 网络隔离标志"
network=$($DOCKER inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$BACKEND" 2>/dev/null | awk '{print $1}')
internal=$($DOCKER network inspect "$network" -f '{{.Internal}}' 2>/dev/null)
echo "  后端容器网络：${network}（internal=${internal}）"
if [ "$internal" = "false" ]; then ok "网络不是 internal（可以出网）"; else bad "网络是 internal，容器无法访问任何外部服务"; fi

echo "== 3. 容器 → 宿主端口"
if [ ${#HOST_PORTS[@]} -eq 0 ]; then
  warn "未提供 --host-port，跳过"
fi
for port in "${HOST_PORTS[@]}"; do
  result=$(can_connect "$HOST_IP" "$port")
  case "$result" in
    open) ok "${HOST_IP}:${port} 可达" ;;
    *113*) bad "${HOST_IP}:${port} 不可达（No route to host，通常是 INPUT 尾部 REJECT）" ;;
    *111*) bad "${HOST_IP}:${port} 被拒绝（端口没监听或只绑了 127.0.0.1）" ;;
    *) bad "${HOST_IP}:${port} 失败：${result}" ;;
  esac
done

echo "== 4. 容器 → 外部数据源"
if [ -n "$EXT_HOST" ] && [ -n "$EXT_PORT" ]; then
  result=$(can_connect "$EXT_HOST" "$EXT_PORT")
  case "$result" in
    open) ok "${EXT_HOST}:${EXT_PORT} 可达" ;;
    *113*) bad "${EXT_HOST}:${EXT_PORT} 不可达（FORWARD 兜底 REJECT，需放行容器网段到目标网段）" ;;
    *) bad "${EXT_HOST}:${EXT_PORT} 失败：${result}" ;;
  esac
else
  warn "未提供 --external-host/--external-port，跳过外部数据源检查"
fi

echo "== 5. 结论"
if [ "$fails" -eq 0 ]; then
  echo "  网络体检通过"
  exit 0
fi
echo "  ${fails} 个失败项，按上面的提示逐条放行后再装。" >&2
echo "  常用修法：" >&2
echo "    iptables -I INPUT 1 -s <容器网段> -d ${HOST_IP}/32 -p tcp --dport <端口> -j ACCEPT" >&2
echo "    iptables -I FORWARD 1 -s <容器网段> -d <目标网段> -j ACCEPT" >&2
echo "  放行后记得持久化：iptables-save > /etc/sysconfig/iptables" >&2
exit 1
