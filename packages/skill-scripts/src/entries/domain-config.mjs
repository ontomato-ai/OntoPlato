#!/usr/bin/env node
import { access, readFile, writeFile } from 'node:fs/promises';
import path, { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { authenticateWithSso, inferDefaultLanguage, resolveConnection } from '../shared/connection.mjs';

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const defaultLanguage = inferDefaultLanguage({ skillDir });
const assert = (condition, message) => { if (!condition) throw new Error(message); };
const english = client => (client.config.locale ?? defaultLanguage).startsWith('en');

export class Client {
  constructor(config = {}) {
    this.config = config;
    this.url = config.url ? new URL(config.url).href.replace(/\/$/, '') : '';
    this.ontologyUrl = this.url ? `${this.url}/api/data-query` : '';
    this.headers = { 'Content-Type': 'application/json', 'Accept-Language': config.locale ?? defaultLanguage };
  }
  async call(endpoint, body) {
    if (!this.ontologyUrl) {
      await this.resolveDefaultConnection();
    }
    const response = await fetch(`${this.ontologyUrl}${endpoint}`, {
      method: body === undefined ? 'GET' : 'POST', headers: this.headers,
      body: body === undefined ? undefined : JSON.stringify(body), redirect: 'error',
    });
    const raw = await response.text();
    let result;
    try { result = JSON.parse(raw); } catch {
      throw new Error(`${endpoint}: ${response.ok ? 'non-JSON response' : `HTTP ${response.status}`}`);
    }
    assert(response.ok && result.success === true, `${endpoint}: ${result.message || `HTTP ${response.status}`}`);
    return result.data;
  }
  async resolveDefaultConnection() {
    const conn = await resolveConnection('ontology', {
      cwd: process.cwd(),
      skillDir,
      defaultLanguage: this.config.locale ?? defaultLanguage,
    });
    this.ontologyUrl = conn.baseUrl;
    if (!this.url) {
      this.url = conn.baseUrl.replace(/\/api\/data-query$/u, '');
    }
    this.headers = { 'Content-Type': 'application/json', ...conn.headers };
    return conn;
  }
  async login(domainId = this.config.domainId) {
    if (!this.config.loginCode && !this.config.passwordEnv) {
      await this.resolveDefaultConnection();
      return [];
    }
    const password = process.env[this.config.passwordEnv];
    assert(password && this.config.loginCode, 'Set loginCode and passwordEnv in the config; load the password environment variable privately');
    const auth = await authenticateWithSso(
      {
        envUrl: this.url,
        ontologyUrl: this.ontologyUrl,
        user: this.config.loginCode,
        password,
        ...(domainId ? { domainId } : {}),
      },
      { language: this.config.locale ?? defaultLanguage, allowDomainSelection: true },
    );
    if (auth.requiresDomainSelection) return auth.domains;
    this.headers.tk = auth.tk;
    return [];
  }
  async domain() {
    await this.login();
    assert(
      this.headers.tk || this.headers['X-API-Key'] || this.headers['X-Ontomato-Callback-Credential'],
      'Choose a domainId from the domains command',
    );
    const metadata = await this.call('/domain-config/metadata');
    assert(metadata.domainId === this.config.domainId, 'Authenticated domain differs from config.domainId');
    assert(metadata.productVersion, 'The running image did not report a product version');
    this.user = { id: metadata.userId, domainId: metadata.domainId };
    this.productVersion = metadata.productVersion;
    return this;
  }
}

export async function snapshot(client, kind = 'release') {
  const result = await client.call(`/domain-config/snapshot?kind=${encodeURIComponent(kind)}`);
  assert(result?.domain, 'Domain is absent from the metadata database');
  const excluded = result.excluded && result.excluded.reason === undefined
    ? {
        ...result.excluded,
        reason: english(client)
          ? 'Owned by workflows or product publication and outside the domain configuration package'
          : '由工作流或应用发布拥有，不在域配置包范围内',
      }
    : result.excluded;
  return {
    ...result,
    ...(excluded !== undefined ? { excluded } : {}),
    service: client.url,
    sourceProductVersion: client.productVersion,
    exportedAt: new Date().toISOString(),
  };
}

export async function saveBundle(file, bundle) {
  await writeFile(file, `${JSON.stringify(bundle, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
}

export function summary(bundle) {
  return { kind: bundle.kind, domain: bundle.domain, excluded: bundle.excluded, counts: Object.fromEntries(
    Object.entries(bundle.tables).map(([table, rows]) => [table, rows.length])), users: bundle.users.length };
}

function buildAuthorizationNotices(client, kind, authorizationChanges) {
  const notices = [];
  if (kind === 'release' && authorizationChanges.removedWorkflowGrants > 0) {
    notices.push(english(client)
      ? 'Original policies were replaced; re-grant the previous member permissions on workflow-generated metrics.'
      : '原策略已替换，工作流生成的指标上原有的成员授权需要重新授予。');
  }
  if (kind === 'release' && authorizationChanges.removedProductGrants > 0) {
    notices.push(english(client)
      ? 'Original policies were replaced; re-grant the previous member permissions on product functions.'
      : '原策略已替换，产品操作登记的函数上原有的成员授权需要重新授予。');
  }
  if (authorizationChanges.skippedGrants?.length > 0) {
    notices.push(english(client)
      ? `Skipped ${authorizationChanges.skippedGrants.length} retained-asset grant(s) because the target asset no longer exists; see authorizationChanges.skippedGrants.`
      : `因对应保留资产已不存在，跳过 ${authorizationChanges.skippedGrants.length} 条保留资产授权；明细见 authorizationChanges.skippedGrants。`);
  }
  if (authorizationChanges.removedPendingGrants > 0) {
    notices.push(english(client)
      ? `Removed ${authorizationChanges.removedPendingGrants} pending grant(s) with deleted policies.`
      : `有 ${authorizationChanges.removedPendingGrants} 条待审批授权随被删除的策略一并移除。`);
  }
  if (authorizationChanges.managementGroupChangeImpliesRead?.length > 0) {
    notices.push(english(client)
      ? `Converted ${authorizationChanges.managementGroupChangeImpliesRead.length} legacy management group(s) with full CHANGE access to CHANGE (also implying READ); see authorizationChanges.managementGroupChangeImpliesRead.`
      : `有 ${authorizationChanges.managementGroupChangeImpliesRead.length} 组旧接口策略含全组更改操作，已换算为更改档（连带查看）；明细见 authorizationChanges.managementGroupChangeImpliesRead。`);
  }
  if (authorizationChanges.managementGroupReconfigurationRequired?.length > 0) {
    notices.push(english(client)
      ? `Skipped ${authorizationChanges.managementGroupReconfigurationRequired.length} partial legacy management group(s) to avoid widening; administrator reconfiguration is required (see authorizationChanges.managementGroupReconfigurationRequired).`
      : `有 ${authorizationChanges.managementGroupReconfigurationRequired.length} 组旧接口策略仅覆盖组内部分操作，按不扩大原则未自动导入，需要管理员重新配置；明细见 authorizationChanges.managementGroupReconfigurationRequired。`);
  }
  return notices;
}

export async function importBundle(client, bundle, backupFile) {
  assert(bundle && typeof bundle === 'object' && !Array.isArray(bundle), 'Package must be a JSON object');
  const { format, formatVersion, sourceProductVersion } = bundle;
  await client.call('/domain-config/preflight/version', {
    targetDomainId: client.user.domainId, bundle: { format, formatVersion, sourceProductVersion },
  });
  assert(bundle.service === client.url, 'This Skill only imports between domains of the same service URL');
  const target = await snapshot(client, 'backup');
  const request = { targetDomainId: client.user.domainId, bundle, expectedTables: target.tables };
  await client.call('/domain-config/preflight', request);
  await saveBundle(backupFile, target);
  console.error(`Backup saved: ${resolve(backupFile)}`);
  const { counts, idMap, authorizationChanges } = await client.call('/domain-config/import', request);
  assert(counts && idMap && authorizationChanges, '/domain-config/import: incomplete import report');
  const notices = buildAuthorizationNotices(client, bundle.kind, authorizationChanges);
  return {
    imported: true,
    domain: target.domain,
    backup: resolve(backupFile),
    excluded: { source: bundle.excluded ?? null, target: target.excluded },
    authorizationChanges: { ...authorizationChanges, notices },
    counts,
    identity: 'Existing accounts, domain memberships and API Keys retained; missing members joined',
    idMap,
  };
}

async function main() {
  const [command, configFile, inputFile, outputFile] = process.argv.slice(2);
  if (command === '--help' || !command) {
    console.log('Usage:\n  node domain-config.mjs domains CONFIG.json\n  node domain-config.mjs export CONFIG.json PACKAGE.json\n  node domain-config.mjs import CONFIG.json PACKAGE.json BACKUP.json\nPasswords come from the environment variable named by config.passwordEnv. Import replaces the package scope and creates BACKUP.json first.');
    return;
  }
  assert(['domains', 'export', 'import'].includes(command), 'Unknown command');
  assert(configFile, 'A config file is required');
  const config = JSON.parse(await readFile(configFile, 'utf8'));
  const client = new Client(config);
  if (command === 'domains') {
    console.log(JSON.stringify(await client.login(null), null, 2));
    return;
  }
  await client.domain();
  assert(inputFile, 'A package path is required');
  if (command === 'export') {
    const bundle = await snapshot(client);
    await saveBundle(inputFile, bundle);
    console.log(JSON.stringify(summary(bundle), null, 2));
  } else {
    assert(outputFile && resolve(inputFile) !== resolve(outputFile), 'Provide a new, separate backup path');
    const bundle = JSON.parse(await readFile(inputFile, 'utf8'));
    const reportFile = `${outputFile}.result.json`;
    try {
      await access(reportFile);
      throw new Error(`Report already exists: ${resolve(reportFile)}`);
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
    const result = await importBundle(client, bundle, outputFile);
    await writeFile(reportFile, `${JSON.stringify(result, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
    delete result.idMap;
    console.log(JSON.stringify({ ...result, report: resolve(reportFile) }, null, 2));
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
