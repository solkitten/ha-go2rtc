
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({channel: 'msedge', headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 375, height: 812}, isMobile: true});
    page.on('dialog', d => d.accept());
    await page.setContent('<meta name="viewport" content="width=device-width, initial-scale=1"><go2rtc-admin-panel></go2rtc-admin-panel>');
    await page.addScriptTag({path: path.resolve(__dirname, '../custom_components/go2rtc_panel/panel.js')});
    await page.evaluate(() => {
      window.ops = [];
      window.stale = false;
      const panel = document.querySelector('go2rtc-admin-panel');
      panel.hass = {callWS: async message => {
        window.ops.push(message.operation);
        const op = message.operation;
        if (op === 'status') return {enabled: true, authenticated: !!message.session};
        if (op === 'login') { if (message.password !== 'test') throw {code:'go2rtc_login'}; return {session:'token'}; }
        if (op === 'streams') return [{name:'Test Camera',viewers:0}];
        if (op === 'config_get') return {yaml:'streams: {}', etag:'rev'};
        if (op === 'config_check') throw {message:'invalid YAML'};
        if (op === 'config_save') {
          if (window.stale) throw {code:'config_conflict', message:'config conflict'};
          return {etag:'new'};
        }
        if (op === 'logs') return {log:'log fixture'};
        return {};
      }};
    });
    for (const width of [320, 375, 1200]) {
      await page.setViewportSize({width, height: 812});
      const card = page.locator('form.signin-card');
      const box = await card.boundingBox();
      assert.ok(box.width <= 360 && box.width <= width - 25);
      assert.ok(Math.abs((box.x + box.width / 2) - width / 2) <= 2);
      assert.notEqual(await card.evaluate(node => getComputedStyle(node).boxShadow), 'none');
    }
    await page.setViewportSize({width: 375, height: 812});
    await page.getByLabel('Username').fill('admin');
    await page.getByLabel('Password').fill('test');
    await page.getByRole('button', {name:'Sign in'}).click();
    await page.getByText('Test Camera').waitFor();
    await page.getByRole('button', {name:'Config', exact:true}).click();
    await page.getByLabel('go2rtc YAML configuration').fill('changed YAML');
    await page.getByRole('button', {name:'Check YAML'}).click();
    await page.getByText('invalid YAML').waitFor();
    await page.evaluate(() => {window.stale = true;});
    await page.getByRole('button', {name:'Save & Restart'}).click();
    await page.getByText('config conflict').waitFor();
    assert.equal(await page.evaluate(() => window.ops.includes('restart')), false);
    await page.evaluate(() => {window.stale = false;});
    await page.getByRole('button', {name:'Save & Restart'}).click();
    await page.getByText('Restart requested.', {exact:false}).waitFor();
    assert.deepEqual(await page.evaluate(() => window.ops.slice(-2)), ['config_save','restart']);
    const fits = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
    assert.ok(fits);
    console.log('Mobile panel flow passed (HA frontend stand-in).');
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
