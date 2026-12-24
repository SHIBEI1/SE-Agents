// Only the trusted probe runs under Node. Candidate JS runs in an isolated browser.
const {chromium} = require('playwright');
const fs = require('node:fs');
const {files, scenario} = JSON.parse(fs.readFileSync(0, 'utf8'));
const origin = 'https://preview.invalid/';
const errors = [], observations = [];
async function launchBrowser() {
  for (const channel of ['msedge', 'chrome', undefined]) {
    try {
      const options = {
        headless: true,
        args: ['--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND'],
      };
      if (channel) options.channel = channel;
      return await chromium.launch(options);
    } catch (_) {
      // 尝试下一个可用浏览器通道
    }
  }
  throw Error('未找到可用的 Edge、Chrome 或 Chromium 浏览器');
}

async function check() {
  const browser = await launchBrowser();
  try {
    const ctx = await browser.newContext({serviceWorkers:'block',acceptDownloads:false});
    await ctx.route('**/*', async route => {
      const u = route.request().url();
      const key = decodeURIComponent(new URL(u).pathname.slice(1));
      if (!u.startsWith(origin) || !Object.hasOwn(files,key)) {
        errors.push('Unexpected request or missing resource: '+u.split('?')[0].slice(0,160));
        return route.abort();
      }
      const mime = {html:'text/html',js:'text/javascript',mjs:'text/javascript',css:'text/css',json:'application/json',svg:'image/svg+xml'};
      return route.fulfill({body:files[key],contentType:(mime[key.split('.').pop()]||'text/plain')+'; charset=utf-8',
        headers:{'Content-Security-Policy':"default-src 'self' 'unsafe-inline' data:; connect-src 'none'; frame-src 'none'; form-action 'none'; object-src 'none'"}});
    });
    const page = await ctx.newPage();
    page.setDefaultTimeout(2500);
    page.on('pageerror', e=>errors.push(e.message.slice(0,400)));
    page.on('console', msg=>{if(msg.type()==='error')errors.push(msg.text().slice(0,300))});
    try {
      for (const width of [390,1280]) {
        await page.setViewportSize({width,height:840});
        await page.goto(origin+'index.html');
        await page.locator('body').waitFor();
        if (!(await page.innerText('body')).trim()) throw Error('Empty page');
        if (await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)) errors.push('Overflow '+width);
        if (scenario) await require(scenario)(page,width,observations);
        observations.push('Loaded '+width);
      }
    } catch(e) { errors.push(e.message.slice(0,600)+' Current UI: '+(await page.innerText('body').catch(()=>'' )).slice(0,400)); }
    console.log(JSON.stringify({errors:errors.slice(0,8),observations}));
  } finally { await browser.close(); }
}
check().catch(e=>{console.error(e.message);process.exitCode=2});
