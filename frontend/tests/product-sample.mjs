/**
 * “看一场完整的面试”走查：不登录、不接模型也能看完，每个按钮跳得到，录下来的话一句不少，核对过的那句能亲手再跑一遍，四种宽度和深浅色都不溢出。
 * 在离线实例上跑：PRODUCT_URL=http://127.0.0.1:19350/ node tests/product-sample.mjs
 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19350/', out = process.env.EVIDENCE_DIR;
assert.equal(new URL(url).hostname, '127.0.0.1');
const sample = JSON.parse(readFileSync(new URL('../src/product/sampleInterview.json', import.meta.url), 'utf8'));
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const errors = [], sent = [];
async function open(options) {
  const page = await (await browser.newContext(options)).newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('response', (r) => { if (r.status() >= 400) errors.push(r.status() + ' ' + r.url()); });
  page.on('request', (r) => { if (r.method() !== 'GET') sent.push(r.method() + ' ' + new URL(r.url()).pathname); });
  return page;
}
const plain = (text) => text.replaceAll('`', '').replace(/\s+/g, '');
const shot = async (page, name) => { if (out) await page.screenshot({ path: path.join(out, name + '.png') }); };
/** 从对话里跳过去，只用键盘跑他当时那种情形，再换一种。跑出来的话写在读屏会念的那一块里。 */
async function rerun(page) {
  const box = page.locator('#sample-rerun'), said = box.locator('[aria-live]');
  await page.getByRole('button', { name: '不信？自己再跑一遍' }).click();
  await page.waitForFunction(() => document.activeElement.id === 'sample-rerun');
  await page.keyboard.press('Tab');
  await shot(page, '04-跳到这里-' + page.viewportSize().width);
  assert.equal(await page.evaluate(() => document.activeElement.innerText.trim()), '在你的电脑上再跑一遍');
  await page.keyboard.press('Enter');
  await said.getByText('client.get调了1次，抛出ConnectionError，没有重试').waitFor();
  assert.equal(await page.evaluate(() => document.activeElement.innerText.trim()), '再跑一遍', '跑完焦点还在按钮上');
  assert.equal(await box.locator('.line-run code').first().innerText(), 'def fetch_order(client, order_id, tries=3):');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await said.getByText('client.get调了3次').waitFor();
  assert.deepEqual(await box.locator('.cases small').allInnerTexts(), ['调了1次', '调了3次'], '两种的次数并排看得到');
  assert.match(await said.innerText(), /^每次请求都超时：.*最后抛出TimeoutError。/);
}
const chips = (page) => page.getByRole('navigation', { name: '这场里值得看的地方' }).getByRole('button');

try {
  const page = await open({ viewport: { width: 1440, height: 900 } });
  await page.goto(url);
  await page.getByRole('button', { name: '看一场完整的面试', exact: true }).click();
  await page.getByRole('heading', { level: 1, name: '看一场完整的面试' }).waitFor();
  assert.equal(new URL(page.url()).hash, '#/sample');
  assert.equal(await page.locator('.lz-nav [aria-current]').count(), 0, '这一页不属于顶栏哪一项');

  // 说清楚这是什么：哪天录的、用的什么模型、候选人不是真人。
  const intro = await page.locator('.sample-page header').innerText();
  for (const word of ['录下来的', '由AI照事先写好的要点代答', '不是真人', '虚构', '没有脚本', '一个字没改']) assert.ok(intro.includes(word), word);

  // 第二场收在下面，点开才有。两场的话一句不少。
  await page.getByText('看第二场的对话').click();
  const heard = plain(await page.locator('.sample-page').innerText());
  for (const session of sample.sessions) for (const turn of session.turns)
    for (const said of [turn.question, turn.answer, turn.control_text, turn.followup_question]) if (said) assert.ok(heard.includes(plain(said)), said);

  // 每个按钮都跳得到，落点不被悬浮的那一排挡住，焦点跟过去。
  const names = await chips(page).allInnerTexts();
  assert.ok(names.length >= 5, names.join('、'));
  for (let i = 0; i < names.length; i++) {
    await chips(page).nth(i).click();
    await page.waitForTimeout(700);
    const spot = await page.evaluate(() => {
      const here = document.activeElement, bar = document.querySelector('.places').getBoundingClientRect(), box = here.getBoundingClientRect();
      return { on: here.matches('li, section'), top: box.top - bar.bottom, seen: box.top < innerHeight };
    });
    assert.ok(spot.on && spot.seen && spot.top >= -1, names[i] + ' ' + JSON.stringify(spot));
  }
  await shot(page, '01-跳到学到的问法');

  // 后退回到首页，直接打开网址也行，键盘按得动。
  await page.goBack();
  await page.getByText('准备面试材料').waitFor();
  await page.goto(url + '#/sample');
  await page.reload();
  await chips(page).first().focus();
  await page.keyboard.press('Enter');
  await page.waitForTimeout(700);
  assert.ok(await page.evaluate(() => !!document.activeElement.querySelector('.notes')), '回车也跳得到');
  await page.getByRole('button', { name: '我也来面一场' }).click();
  await page.getByText('准备面试材料').waitFor();
  assert.equal(await page.evaluate(() => Object.keys({ ...localStorage, ...sessionStorage }).filter((k) => /token/.test(k)).length), 0, '看录像不建账号');
  assert.deepEqual(sent, [], '看录像不提交任何内容，也不调用模型');

  await page.goto(url + '#/sample');
  await rerun(page);
  assert.deepEqual(sent, Array(2).fill('POST /api/sample/rerun'), '再跑一遍只发情形，不登录');
  // 跑不起来时说怎么办，再点一次就好。
  await page.route('**/api/sample/rerun', (r) => r.fulfill({ status: 503, json: { detail: '这次没跑起来，电脑可能正忙。等几秒，再点一次。' } }), { times: 1 });
  await page.locator('#sample-rerun').getByRole('button', { name: '第一次超时，第二次查到' }).click();
  await page.locator('#sample-rerun').getByRole('alert').getByText('再点一次').waitFor();
  assert.match(errors.pop(), /^503 .*rerun$/);
  await page.locator('#sample-rerun').getByRole('button', { name: '再跑一遍', exact: true }).click();
  await page.getByText('最后返回第2次查到的订单').waitFor();

  for (const [width, height] of [[1440, 900], [1024, 768], [768, 1024], [390, 844]]) for (const colorScheme of ['light', 'dark']) {
    const p = await open({ viewport: { width, height }, colorScheme, reducedMotion: 'reduce' });
    await p.goto(url + '#/sample');
    await p.getByRole('heading', { level: 1 }).waitFor();
    await p.getByText('看第二场的对话').click();
    await rerun(p);
    await p.locator('#sample-rerun').evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + scrollY - 150));
    await shot(p, '03-再跑一遍-' + width + '-' + colorScheme);
    const wide = await p.evaluate(() => ({ page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      out: [...document.querySelectorAll('.sample-page *')].filter((el) => !el.closest('.places, pre, .line-run ol') && el.getBoundingClientRect().right > innerWidth + 1).map((el) => el.className) }));
    assert.ok(wide.page <= 0 && !wide.out.length, width + colorScheme + ' 横向溢出 ' + JSON.stringify(wide));
    await p.evaluate(() => window.scrollTo(0, 0));
    await shot(p, '02-' + width + '-' + colorScheme);
    await p.close();
  }
  assert.deepEqual(errors, []);
  console.log('看一场完整的面试：走查通过，' + names.length + '处都跳得到');
} finally {
  await browser.close();
}
