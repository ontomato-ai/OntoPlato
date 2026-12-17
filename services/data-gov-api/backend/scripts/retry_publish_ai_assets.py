"""耐心重试发布资产索引（多会话协作：其他会话正在编辑 Prompt 内容/摘要）。

每次尝试先前向合并摘要再发布；两次尝试间隔 60s，避免与正在编辑的会话
互相踩写。成功即退出；全部失败返回 1。
"""
import subprocess
import sys
import time

ATTEMPTS = 20
SLEEP_SECONDS = 60

for attempt in range(1, ATTEMPTS + 1):
    subprocess.run(
        [sys.executable, "-B", "scripts/sync_prompt_asset_digests.py"],
        capture_output=True,
        text=True,
    )
    publish = subprocess.run(
        [
            sys.executable,
            "scripts/build_ai_asset_index.py",
            "--root",
            "/app/prompt_assets",
            "--publish-root",
            "/app/storage/.runtime/ai_assets",
        ],
        capture_output=True,
        text=True,
    )
    if publish.returncode == 0:
        print(f"[publish] attempt {attempt} succeeded", flush=True)
        sys.exit(0)
    tail = (publish.stderr or "").strip().splitlines()
    print(
        f"[publish] attempt {attempt} failed: {tail[-1][:140] if tail else publish.returncode}",
        flush=True,
    )
    time.sleep(SLEEP_SECONDS)
print("[publish] all attempts failed", flush=True)
sys.exit(1)
