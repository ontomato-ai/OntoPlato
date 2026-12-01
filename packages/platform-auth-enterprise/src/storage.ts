import type { RequestIdentity } from "@ontomato/contracts/identity";

/*
 * 平台登录态的唯一存储：同一 origin 下工作台与本体管理器共用这三个键（一套平台一个 origin）。
 * 有效 token 优先于 API Key；user 只供展示与落点判定，不作权限裁决。
 */
export const TOKEN_KEY = "data_agent_token";
export const USER_INFO_KEY = "data_agent_user";
export const API_KEY_STORAGE_KEY = "data_agent_apikey";

export interface UserInfo extends Partial<
  Pick<RequestIdentity, "userId" | "domainId" | "domainName" | "loginCode" | "userName">
> {
  id?: string;
  roles?: unknown;
  [key: string]: unknown;
}

function read(key: string): string | null {
  if (typeof localStorage === "undefined") return null;
  return localStorage.getItem(key);
}

function write(key: string, value: string): void {
  if (typeof localStorage === "undefined") return;
  localStorage.setItem(key, value);
}

function remove(key: string): void {
  if (typeof localStorage === "undefined") return;
  localStorage.removeItem(key);
}

export function getToken(): string | null {
  return read(TOKEN_KEY);
}

export function setToken(token: string): void {
  write(TOKEN_KEY, token);
}

export function removeToken(): void {
  remove(TOKEN_KEY);
}

export function getApiKey(): string | null {
  return read(API_KEY_STORAGE_KEY);
}

export function setApiKey(apiKey: string): void {
  write(API_KEY_STORAGE_KEY, apiKey);
}

export function removeApiKey(): void {
  remove(API_KEY_STORAGE_KEY);
}

export function hasApiKey(): boolean {
  return !!getApiKey();
}

/** 当前生效凭据（token 优先）：请求发出时记下它，响应迟到时用来判断是否仍属于当前登录态。 */
export function currentCredential(): string | null {
  return getToken() || getApiKey();
}

export function isAuthenticated(): boolean {
  return !!currentCredential();
}

function normalizeUserInfo(info: UserInfo): void {
  if (!info.userId && info.id) {
    info.userId = String(info.id);
  }
}

export function getUserInfo(): UserInfo | null {
  const info = read(USER_INFO_KEY);
  if (!info) return null;
  try {
    const parsed = JSON.parse(info) as UserInfo;
    normalizeUserInfo(parsed);
    return parsed;
  } catch {
    return null;
  }
}

export function setUserInfo(info: UserInfo): void {
  normalizeUserInfo(info);
  write(USER_INFO_KEY, JSON.stringify(info));
}

export function removeUserInfo(): void {
  remove(USER_INFO_KEY);
}

export function clearAuth(): void {
  removeToken();
  removeUserInfo();
  removeApiKey();
}

/**
 * 发布密码或票据登录签发的完整新身份。先换 user 再写 token：其他页面的 storage 监听读到新 token 时，
 * 配套 user 已经就位；token 写入后它已优先于旧 API Key，最后再清掉旧 API Key。
 */
export function storeLoginResult(tk: string, user: UserInfo | null): void {
  removeUserInfo();
  if (user) setUserInfo(user);
  setToken(tk);
  removeApiKey();
}

/** datarag 种子的平台管理员角色名。 */
const SUPER_ADMIN_ROLE = "superAdmin";

/** 平台管理员：角色来自服务端登录／verify 返回的用户信息，且没有域。 */
export function isSuperAdmin(user: UserInfo | null = getUserInfo()): boolean {
  const roles = user?.roles;
  return !!user && !user.domainId && Array.isArray(roles) && roles.includes(SUPER_ADMIN_ROLE);
}
