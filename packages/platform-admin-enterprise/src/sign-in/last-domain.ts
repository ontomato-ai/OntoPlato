import type { LoginDomain } from "@enterprise/platform-auth-enterprise";

// 浏览器本地按登录名记住上次密码登录成功进入的域，只作登录页展示与预填，不作授权依据。
// 存为 [登录名, 域] 列表，最近使用在前，只留最近几个账号；存储不可用或内容损坏时当没有记录。
const STORAGE_KEY = "data_agent_last_domains";
const MAX_ACCOUNTS = 5;

function read(): Map<string, LoginDomain> {
  try {
    return new Map(JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]"));
  } catch {
    return new Map();
  }
}

function write(entries: Map<string, LoginDomain>): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify([...entries].slice(0, MAX_ACCOUNTS)));
  } catch {
    // 存储不可用：本次不记住。
  }
}

export function getLastDomain(loginCode: string): LoginDomain | undefined {
  return read().get(loginCode);
}

export function rememberLastDomain(loginCode: string, domain: LoginDomain): void {
  const entries = read();
  entries.delete(loginCode);
  write(new Map([[loginCode, domain], ...entries]));
}

export function forgetLastDomain(loginCode: string): void {
  const entries = read();
  entries.delete(loginCode);
  write(entries);
}
