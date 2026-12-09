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
      // Exchanging the platform session is a POST by design; it writes nothing.
      if (path.startsWith('/api/datagov-session')) return;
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
    const workbench = page.frameLocator('iframe[title="数据治理工作台"]');
    await workbench.locator('.project-shell').waitFor({ timeout: 40000 });
    const skip = workbench.getByText('本次跳过', { exact: true });
    if (await skip.isVisible().catch(() => false)) {
      await skip.click();
      await page.waitForTimeout(400);
    }

    // The module keeps the original workbench; the sync page reads the platform.
    await workbench.locator('.shell-menu-label').getByText('数据同步', { exact: true }).click();
    let syncFrame = null;
    for (let attempt = 0; attempt < 40 && !syncFrame; attempt += 1) {
      await page.waitForTimeout(1000);
      syncFrame = page.frames().find(frame => frame.url().includes('/apps/app-datagov-workbench/sync'));
    }
    if (!syncFrame) throw new Error('sync frame did not mount');
    await syncFrame.locator('.sync-v2-nav').waitFor({ timeout: 20000 });
    // The page keeps its original sections, so land on the task list explicitly.
  await syncFrame.locator('.sync-v2-nav-item', { hasText: '同步任务' }).first().click().catch(() => {});
  await syncFrame.locator('.sync-run-card').first().waitFor({ timeout: 25000 });
    const writeButtons = (await syncFrame.locator('button').allInnerTexts())
      .filter(text => /发起同步|删除|重试/.test(text));
    if (writeButtons.length) failures.push(`sync page exposed write actions: ${writeButtons.join(',')}`);
    if (syncPageWrites.length) failures.push(`non-read calls from the page: ${[...new Set(syncPageWrites)].join(', ')}`);
    await page.screenshot({ path: `${OUT}/journey-2-sync.png` });

    // Knowledge hands off into the module's own conversation, not another page.
    await workbench.locator('.shell-menu-label').getByText('资料库', { exact: true }).click();
    await page.waitForTimeout(1500);
    const innerFrame = page.frames().find(frame => frame.url().includes('15175'));
    if (!innerFrame) throw new Error('workbench frame did not mount');
    await innerFrame.evaluate(() => {
      const context = window.__DATAGOV_EMBED_CONTEXT__;
      window.parent.postMessage({ type: 'datagov:knowledge-draft', action: 'document', token: context.token }, context.origin);
    });
    const chatFrame = page.frameLocator('iframe[title="治理对话"]');
    await chatFrame.locator('textarea').first().waitFor({ timeout: 30000 });
    const prefill = await chatFrame.locator('textarea').first().inputValue();
    if (!/资料|提取|原文/.test(prefill)) failures.push(`knowledge hand-off did not prefill the conversation: ${prefill.slice(0, 40)}`);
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


