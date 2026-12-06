import crypto from 'node:crypto';

export class Client {
  constructor(url, credentials = {}) {
    const parsed = new URL(url);
    if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash) throw Error('Use a base HTTP(S) URL without credentials, query or fragment');
    this.url = url.replace(/\/$/, '');
    this.credentials = credentials;
  }
  async request(path, body, method, extra = {}) {
    const response = await fetch(this.url + path, {
      method: method ?? (body === undefined ? 'GET' : 'POST'),
      headers: { 'Content-Type': 'application/json', 'Accept-Language': 'zh-CN', ...this.credentials, ...extra },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      signal: AbortSignal.timeout(180000),
      redirect: 'error',
    });
    if (response.status === 204) return null;
    const text = await response.text();
    let value;
    try { value = JSON.parse(text); } catch { throw Error(`${path}: HTTP ${response.status}, invalid JSON`); }
    // Do not print response bodies: authentication errors and forms can contain secrets.
    if (!response.ok || value.success === false) throw Error(`${path}: HTTP ${response.status} (${value.code ?? value.error?.code ?? 'request failed'})`);
    return value.data ?? value;
  }
  api(path, body) { return this.request('/api/data-query' + path, body); }
  async encrypt(text) {
    let { publicKey } = await this.api('/sso/publicKey');
    if (!publicKey.includes('BEGIN')) publicKey = `-----BEGIN PUBLIC KEY-----\n${publicKey}\n-----END PUBLIC KEY-----`;
    return crypto.publicEncrypt({ key: publicKey, padding: crypto.constants.RSA_PKCS1_PADDING }, Buffer.from(text)).toString('base64');
  }
  async login(username, password, domainId) {
    const auth = await this.api('/sso/doLogin', { loginCode: await this.encrypt(username), password: await this.encrypt(password), ...(domainId ? { domainId } : {}) });
    if (!auth.tk) throw Error('Login returned no token');
    this.credentials = { tk: auth.tk };
    return auth;
  }
}

export async function waitFor(read, accept, label, timeoutMs = 180000) {
  const deadline = Date.now() + timeoutMs;
  let lastProgress = Date.now();
  while (Date.now() < deadline) {
    const result = await read();
    if (accept(result)) return result;
    if(Date.now()-lastProgress>45000){console.log(`Waiting for ${label}…`);lastProgress=Date.now();}
    await new Promise(resolve => setTimeout(resolve, timeoutMs>300000?10000:2000));
  }
  throw Error(`Timed out waiting for ${label}; inspect state before retrying`);
}
