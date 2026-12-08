#!/bin/bash
# 启动后端 - Windows 宿主机运行，连接 Docker 中的 PG/Redis

# 获取 WSL2 IP
WSL_IP=$(wsl -e sh -c "ip addr show eth0 | grep 'inet ' | awk '{print \$2}' | cut -d/ -f1" 2>/dev/null | tr -d '\r' | sed 's/.* //')
if [ -z "$WSL_IP" ]; then
    echo "ERROR: 无法获取 WSL2 IP，Docker Desktop 是否运行？"
    exit 1
fi
echo "WSL2 IP: $WSL_IP"

# 激活虚拟环境
source venv/Scripts/activate

# 设置环境变量
export DATABASE_URL="postgresql+asyncpg://datagov:datagov@${WSL_IP}:5432/datagov"
export REDIS_URL="redis://${WSL_IP}:6379/0"

# 启动
cd "$(dirname "$0")"
# 使用普通 Uvicorn 进程，代码变更通过显式重启加载，避免热重载打断长任务和浏览器验收。
uvicorn app.main:app --host 0.0.0.0 --port 9082
