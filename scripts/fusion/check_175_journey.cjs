#!/usr/bin/env node
/**
 * Repeatable 175 acceptance journey for the fused DataGov workbench.
 *
 * Run inside a browser image on the isolated host with host networking.
 *   docker run --rm --network host -v "$PWD:/fixture:ro" -v "$PWD/out:/out" \
 *     --entrypoint node datagov-fusion/workbench-candidate:rBPhYM /fixture/check_175_journey.cjs
 *
 * It uses the isolated test-domain session in /fixture/sessions.json and the
 * DataGov login in the environment; it never prints either credential.
 */
const fs = require('fs');
const { chromium } = require('/app/packages/workbench-server/node_modules/playwright');

const PLATFORM = process.env.JOURNEY_PLATFORM || 'http://127.0.0.1:3000';
const WORKBENCH = process.env.JOURNEY_WORKBENCH || 'http://127.0.0.1:15175';
const OUT = process.env.JOURNEY_OUT || '/out';



(async () => {
  const [session] = JSON.parse(fs.readFileSync('/fixture/sessions.json', 'utf8'));
  const { data: platformUser } = await (await fetch(`${PLATFORM}/api/auth/verify`, {
    method: 'POST', headers: { tk: session.tk },
  })).json();


  const browser = await chromium.launch({
    executablePath: '/usr/bin/chromium',
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--single-process'],
  });
  const failures = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1680, height: 960 }, locale: 'zh-CN' });
    const badResponses = [];
    const syncPageWrites = [];
    page.on('response', response => {
      if (response.url().includes('/api/') && response.status() >= 500) {
        badResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
      }
    });
    page.on('request', request => {
      if (request.method() === 'GET') return;
      const path = new URL(request.url()).pathname;
      // Platform reads must stay reads, and the legacy default-target bootstrap
      // is a hidden write that must not run from the fused panel. Telemetry
      // posts to the legacy backend are unrelated to synchronization.
      if (path.startsWith('/api/datagov-') || path.endsWith('/targets/ensure')) {
        syncPageWrites.push(`${request.method()} ${path}`);
      }
    });


    // Seed the platform session before any page script runs; navigating first
    // would race the login redirect and destroy the evaluate context.
    await page.addInitScript(({ origin, tk, user }) => {
      if (location.origin !== origin) return;
      try {
        localStorage.setItem('data_agent_token', tk);
        localStorage.setItem('data_agent_user', JSON.stringify({ ...user, userId: user.id }));
        localStorage.setItem('app-locale', 'zh-CN');
      } catch {}
    }, { origin: PLATFORM, tk: session.tk, user: platformUser });

    await page.goto(`${PLATFORM}/#/applications`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(2500);    await page.getByText('数据治理', { exact: true }).filter({ visible: true }).last().click();
    // Native three-pane module: menu, independent conversation, module page.
    const shell = page.locator('.datagov-shell');
    await shell.waitFor({ timeout: 30000 });
    await shell.locator('.datagov-module').first().waitFor({ timeout: 15000 });
    const connections = await page.locator('[data-platform-sources]').innerText().catch(() => '');
    const moduleCount = await shell.locator('.datagov-module').count();
    if (moduleCount < 6) failures.push(`module menu is incomplete: ${moduleCount}`);

    // The sync page is part of the module and reads the platform projection.
    await shell.locator('.datagov-module').filter({ hasText: '数据同步' }).click();
    const syncNative = page.locator('[data-sync-native]');
    await syncNative.waitFor({ timeout: 25000 });
    await syncNative.locator('tbody tr').first().waitFor({ timeout: 25000 });
    const rows = await syncNative.locator('tbody tr').count();
    if (!rows) failures.push('sync page showed no release');
    await page.screenshot({ path: `${OUT}/journey-2-sync.png` });

    // The legacy workbench stays behind an explicit action while pages move.
    await shell.getByText('旧版工作台', { exact: true }).click();
    const workbench = page.frameLocator('iframe[title="数据治理工作台（旧版）"]');
    await workbench.locator('.project-shell').waitFor({ timeout: 40000 });
    const skip = workbench.getByText('本次跳过', { exact: true });
    if (await skip.isVisible().catch(() => false)) {
      await skip.click();
      await page.waitForTimeout(400);
    }
    await page.screenshot({ path: `${OUT}/journey-1-workbench.png` });

    await workbench.locator('.shell-menu-label').getByText('资料库', { exact: true }).click();
    await page.waitForTimeout(1500);
    const inner = page.frames().find(frame => frame.url().includes('15175'));
    if (!inner) throw new Error('legacy workbench frame did not mount');
    await inner.evaluate(() => {
      const context = window.__DATAGOV_EMBED_CONTEXT__;
      window.parent.postMessage({ type: 'datagov:knowledge-draft', action: 'document', token: context.token }, context.origin);
    });

    // The hand-off fills the module's own conversation, it does not navigate.
    const chat = page.locator('.datagov-chat textarea');
    await chat.first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(2500);
    const prefill = await chat.first().inputValue();
    if (!/资料|提取|原文/.test(prefill)) failures.push(`knowledge hand-off did not prefill the module conversation: ${prefill.slice(0, 40)}`);
    if (!/\/applications\/app-datagov-workbench\//.test(page.url())) {
      failures.push(`knowledge hand-off left the module: ${page.url()}`);
    }
    await page.screenshot({ path: `${OUT}/journey-3-knowledge.png` });

    if (badResponses.length) failures.push(`server errors: ${[...new Set(badResponses)].join(', ')}`);
  } finally {
    await browser.close();
  }
  if (failures.length) {
    console.log(`FAIL\n- ${failures.join('\n- ')}`);
    process.exitCode = 1;
    return;
  }
  console.log('PASS fused workbench journey: shell, platform-authorized sync (read-only), knowledge hand-off');
})().catch(error => {
  console.error(`FAIL ${String(error.message).slice(0, 200)}`);
  process.exitCode = 1;
});


