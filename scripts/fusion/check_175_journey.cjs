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
    const workbench = page.frameLocator('iframe[title="数据治理工作台"]');
    await workbench.locator('.project-shell').waitFor({ timeout: 30000 });
    const skip = workbench.getByText('本次跳过', { exact: true });
    if (await skip.isVisible().catch(() => false)) await skip.click();
    const connections = await workbench.locator('[data-platform-sources]').innerText().catch(() => '');
    if (!/平台连接/.test(connections)) failures.push(`platform connection catalogue missing from the module: "${connections}"`);
    // The fused module shows one workbench at a time; the left menu is the switcher.
    const tabStrip = page.frames().find(frame => frame.url().includes('15175'))
      ? await page.frames().find(frame => frame.url().includes('15175')).locator('.window-host-tabs').count() : -1;
    if (tabStrip !== 0) failures.push(`workbench still renders a tab strip (${tabStrip})`);
    await page.screenshot({ path: `${OUT}/journey-1-workbench.png` });


    // The original sync module must render real platform reads, read-only.
    // The sync list is a platform page inside the panel: opened from the embedded
    // workbench, it renders without a second application frame.
    const moduleUrl = page.url();
    await workbench.locator('.shell-menu-label').getByText('数据同步', { exact: true }).click();
    const syncNative = page.locator('[data-sync-native]');
    await syncNative.waitFor({ timeout: 25000 });
    await syncNative.locator('tbody tr').first().waitFor({ timeout: 25000 });
    if (page.url() !== moduleUrl) failures.push(`sync view left the module: ${page.url()}`);
    if (page.frames().some(frame => frame.url().includes('/apps/app-datagov-workbench/sync'))) {
      failures.push('sync view still mounts the legacy sync application');
    }
    const writeButtons = (await syncNative.locator('button').allInnerTexts())
      .filter(text => /发起同步|删除|重试/.test(text));
    if (writeButtons.length) failures.push(`sync page exposed write actions: ${writeButtons.join(',')}`);
    if (syncPageWrites.length) failures.push(`non-read calls from the page: ${[...new Set(syncPageWrites)].join(', ')}`);
    await page.screenshot({ path: `${OUT}/journey-2-sync.png` });
    // Back to the workbench before the knowledge hand-off step.
    await page.locator('.datagov-views button').filter({ hasText: '工作台' }).click();
    await workbench.locator('.project-shell').waitFor({ timeout: 20000 });

    // The middle pane hands the prompt to the platform conversation instead of
    // answering locally, so identity and skills stay on the platform.
    await workbench.locator('.shell-menu-label').getByText('资料库', { exact: true }).click();
    await page.waitForTimeout(2000);
    await page.waitForTimeout(1500);
    // The workbench may still navigate (sign-in bridge, startup recovery, lazy
    // route). Dispatch from whichever frame currently hosts it, retrying when a
    // navigation destroys the execution context mid-call.
    async function dispatchKnowledge() {
      for (let attempt = 0; attempt < 3; attempt += 1) {
        const inner = page.frames().find(frame => frame.url().includes('15175'));
        if (!inner) { await page.waitForTimeout(1500); continue; }
        try {
          await inner.evaluate(() => {
            const context = window.__DATAGOV_EMBED_CONTEXT__;
            window.parent.postMessage({ type: 'datagov:knowledge-draft', action: 'document', token: context.token }, context.origin);
          });
          return;
        } catch {
          await page.waitForTimeout(2000);
        }
      }
      throw new Error('knowledge hand-off could not be dispatched');
    }
    await dispatchKnowledge();
    // The conversation opens inside the module now: same platform address, chat in
    // an overlay above the workbench, prefilled with the governance agent.
    const chatFrame = page.frameLocator('iframe[title="治理对话"]');
    await chatFrame.locator('textarea').first().waitFor({ timeout: 30000 });
    const prefill = await chatFrame.locator('textarea').first().inputValue();
    if (!prefill.trim()) failures.push('knowledge hand-off did not prefill the conversation');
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


