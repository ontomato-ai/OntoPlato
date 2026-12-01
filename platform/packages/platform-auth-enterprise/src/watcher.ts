import { API_KEY_STORAGE_KEY, currentCredential, TOKEN_KEY } from "./storage";
import type { PlatformAuth } from "./client";

/**
 * 两次探测之间的最小间隔；须小于心跳间隔，避免聚焦探测挤占心跳窗口、把实际间隔拉长到近两倍。
 */
const MIN_VERIFY_INTERVAL_MS = 30 * 1000;
/** 页面可见期间的低频心跳。 */
const HEARTBEAT_INTERVAL_MS = 60 * 1000;

let started: (() => void) | null = null;

/**
 * 页面级会话监视，工作台与管理器各启动一次：
 * - 其他标签页换了生效凭据（token 优先，移除 token 可能露出另一个 Key）时整页重建，不让旧凭据的数据和订阅留在新身份下；
 * - 三项凭据都被移除（登出或失效）时走认证失效出口进入登录页；
 * - 回到前台或心跳时向服务端校验，明确无效才失效，网络或服务端异常不登出。
 * 后台页面把重建与登出推迟到重新可见时，并在那时按当前存储重新判断。返回停止函数；重复启动不重复注册。
 */
export function startSessionWatcher(auth: PlatformAuth): () => void {
  if (started) return started;
  let lastProbeAt = 0;
  let heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  let pendingCrossTabLogout = false;
  const pageCredential = currentCredential();

  function reloadChangedSession(): boolean {
    const credential = currentCredential();
    if (credential && credential !== pageCredential) {
      window.location.reload();
      return true;
    }
    return false;
  }

  async function probeSession(): Promise<void> {
    if (!currentCredential()) return;
    const now = Date.now();
    if (now - lastProbeAt < MIN_VERIFY_INTERVAL_MS) return;
    lastProbeAt = now;
    const probed = currentCredential();
    if ((await auth.verifySessionOnce()) === "invalid") auth.expire(probed);
  }

  function startHeartbeat(): void {
    if (heartbeatTimer) return;
    heartbeatTimer = setInterval(() => void probeSession(), HEARTBEAT_INTERVAL_MS);
  }

  function stopHeartbeat(): void {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  }

  function handleVisibilityChange(): void {
    if (document.visibilityState === "visible") {
      if (reloadChangedSession()) return;
      if (pendingCrossTabLogout) {
        pendingCrossTabLogout = false;
        if (!currentCredential()) {
          auth.expire();
          return;
        }
      }
      void probeSession();
      startHeartbeat();
    } else {
      stopHeartbeat();
    }
  }

  function handleWindowFocus(): void {
    if (reloadChangedSession()) return;
    void probeSession();
  }

  function handleStorageEvent(event: StorageEvent): void {
    if (event.key !== TOKEN_KEY && event.key !== API_KEY_STORAGE_KEY && event.key !== null) return;
    if (currentCredential()) {
      pendingCrossTabLogout = false;
      if (document.visibilityState === "visible") reloadChangedSession();
      return;
    }
    if (document.visibilityState === "visible") auth.expire();
    else pendingCrossTabLogout = true;
  }

  document.addEventListener("visibilitychange", handleVisibilityChange);
  window.addEventListener("focus", handleWindowFocus);
  window.addEventListener("storage", handleStorageEvent);
  if (document.visibilityState === "visible") startHeartbeat();

  started = () => {
    document.removeEventListener("visibilitychange", handleVisibilityChange);
    window.removeEventListener("focus", handleWindowFocus);
    window.removeEventListener("storage", handleStorageEvent);
    stopHeartbeat();
    started = null;
  };
  return started;
}
