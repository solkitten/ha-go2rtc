
const { chromium } = require('playwright');
const assert = require('node:assert/strict');

(async () => {
  const browser = await chromium.launch({channel: 'msedge', headless: true});
  try {
    const context = await browser.newContext({viewport: {width: 375, height: 812}, isMobile: true});
    const page = await context.newPage();
    page.on('dialog', d => d.accept());
    const address = process.env.HA_PROXY_TEST_URL;
    await page.goto(address);
    const frame = page.frameLocator('go2rtc-admin-panel iframe');
    const login = frame.getByRole('heading', {name:'Sign in'});
    await login.waitFor();
    const iframe = page.locator('go2rtc-admin-panel iframe');
    for (const viewport of [{width:375,height:812}, {width:1024,height:690}]) {
      await page.setViewportSize(viewport);
      await page.waitForFunction(() => {
        const iframe = document.querySelector('go2rtc-admin-panel').shadowRoot.querySelector('iframe');
        const rect = iframe.getBoundingClientRect();
        return rect.top >= 48 && rect.height > window.visualViewport.height - 120 &&
          Math.abs(rect.bottom - window.visualViewport.height) <= 2;
      });
      assert.ok((await iframe.boundingBox()).height > viewport.height - 120);
    }
    assert.equal(await frame.locator('form').count(), 1);
    let css;
    for (let i=0; i<30 && !css; i++) {
      css = await frame.locator('html').evaluate(node => getComputedStyle(node).getPropertyValue('--ui-bg').trim());
      if (!css) await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.ok(css, 'Original go2rtc stylesheet was applied');
    await frame.getByLabel('Username').fill('fixture');
    await frame.getByLabel('Password').fill('fixture-pass');
    await frame.getByText('camera-demo').waitFor({state:'hidden'});
    await frame.getByRole('button', {name:'Sign in'}).click();
    await frame.getByText('camera-demo', {exact:true}).waitFor();
    await page.reload();
    await frame.getByText('camera-demo', {exact:true}).waitFor();
    assert.equal(await login.count(), 0, 'Refresh retained upstream auth');
    assert.equal((await page.request.post(new URL('/fixture-restart', address).href)).status(), 204);
    await page.reload();
    await frame.getByText('camera-demo', {exact:true}).waitFor();
    assert.equal(await login.count(), 0, 'Session restored after restarting go2rtc and replacing the HA proxy');
    const reopened = await page.context().newPage();
    await reopened.goto(address);
    await reopened.frameLocator('go2rtc-admin-panel iframe').getByText('camera-demo', {exact:true}).waitFor();
    await reopened.close();
    assert.equal(await login.count(), 0, 'Opening a separate tab did not log out the first one');

    await frame.getByRole('link', {name:'Links', exact:true}).click();
    await frame.getByRole('heading', {name:'H264/H265 source'}).waitFor();
    await frame.getByRole('heading', {name:'MJPEG source'}).waitFor();
    assert.equal(await frame.getByRole('link', {name:'rtsp', exact:true}).count(), 3);
    await frame.getByRole('link',{name:'Config', exact:true}).click();
    const editor = frame.locator('textarea').first();
    await editor.waitFor();
    await editor.fill((await editor.inputValue()) + '\n# saved through HA proxy\n');
    await frame.getByRole('button',{name:'Save', exact:true}).click();
    await frame.getByText(/saved/i).first().waitFor();
    const fits = await frame.locator('html').evaluate(node => node.scrollWidth <= node.clientWidth);
    assert.ok(fits);
    await frame.getByRole('button',{name:/sign out|log out/i}).click();
    await login.waitFor();
    await page.reload();
    await login.waitFor();
    console.log('Original go2rtc styles, sign-in, reload, save and logout passed through the HA proxy fixture.');
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
