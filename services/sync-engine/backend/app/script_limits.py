"""脚本子进程的 Linux 资源限制入口；设置后 exec，避免在线程中使用 preexec_fn。"""
import json
import os
import sys

if __name__ == '__main__':
    budget = json.loads(sys.argv[1])
    if budget:
        if os.name != 'posix':
            raise RuntimeError('当前平台不支持此脚本资源预算，请使用 Linux 执行器')
        import resource
        if budget.get('cpu_seconds'):
            seconds = int(budget['cpu_seconds'])
            resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
        if budget.get('memory_mb'):
            size = int(budget['memory_mb']) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (size, size))
    os.execvpe(sys.argv[2], sys.argv[2:], os.environ)
