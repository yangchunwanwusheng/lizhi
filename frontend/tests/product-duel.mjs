/** 当场对质的浏览器走查。前半只靠执行，离线实例也能跑。后半需要接上真实模型，加WITH_MODEL=1。 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const out = process.env.EVIDENCE_DIR;
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:18963/';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
const errors = [];
p.on('pageerror', (error) => errors.push(error.message));
p.on('response', (res) => { if (res.status() >= 500 && res.status() !== 503) errors.push(res.status() + ' ' + res.url()); });
p.setDefaultTimeout(20000);
const btn = (name) => p.getByRole('button', { name, exact: true });
const shot = async (name) => {
  await p.waitForTimeout(350);
  if (out) await p.screenshot({ path: path.join(out, name + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' 横向溢出');
};
async function settled(name) {
  const began = Date.now();
  await p.locator('.duel-part').first().waitFor({ timeout: 40000 });
  const first = Date.now() - began;
  if (name) await shot(name);
  await p.locator('.duel-verdict[data-state="done"]').waitFor({ timeout: 90000 });
  console.log('拆句', first, 'ms，全部核完', Date.now() - began, 'ms，', (await p.locator('.duel-verdict h2').innerText()).replace(/\s+/g, ' '));
  return Promise.all((await p.locator('.duel-part').all()).map((x) => x.getAttribute('data-kind')));
}
try {
  await p.goto(url);
  await p.getByRole('button', { name: /听面试官说错一句/ }).waitFor();
  await shot('00-首页');
  await p.getByRole('button', { name: /听面试官说错一句/ }).click();
  await p.locator('.duel-round blockquote').waitFor({ timeout: 40000 });
  await shot('01-面试官说');
  const total = await p.locator('.duel-dots li').count();
  let slipped = 0;
  for (let i = 0; i < total; i++) {
    await btn('是这样').click(); // 句句点头，总会中招
    await p.locator('.duel-reveal').waitFor();
    assert.ok(await p.locator('.line-run li.mark').count() >= 1, '揭晓时要在代码上标出是哪一行');
    const said = (await p.locator('.duel-reveal').innerText()).match(/分别试过改动第([\d、]+)行，在对应情形下结果和这句话对不上/)?.[1];
    if (said) assert.equal(said, (await p.locator('.line-run li.mark .line-no').allInnerTexts()).join('、'), '说的是哪几行，代码上标的就要是哪几行');
    if (await p.locator('.duel-reveal[data-right="false"]').count() && !slipped++) {
      await shot('02-点头了');
      await btn('现场跑一遍').click();
      await p.locator('.line-run:not(.still) li.seen').first().waitFor();
      await p.getByRole('button', { name: '记下来，明天再考我' }).click();
      await p.getByText('记下了，明天再考你').waitFor();
      await shot('03-现场执行');
    }
    await p.locator('.duel-reveal .lz-primary').click();
  }
  assert.ok(slipped >= 1, '五句里至少有一句是错的');
  await p.getByRole('heading', { name: /你跟着点了/ }).waitFor();
  await shot('04-这一轮');
  await btn('换几句，再来一轮').click();
  await btn('不对').waitFor();
  await p.reload();
  await p.locator('.duel-board').waitFor();
  await btn('换一段代码').click();
  await p.getByRole('heading', { name: '错位清单' }).waitFor();
  assert.ok(await p.locator('.gap-list li').count() >= 1);
  await shot('05-入口');
  await btn('先练一次').first().click();
  await p.getByText('上次说错的那一处，换两句再考').waitFor();
  await shot('06-再考这一处');

  if (process.env.WITH_MODEL) {
    await btn('换一段代码').click();
    await p.getByRole('button', { name: /同一请求只下一次单/ }).click().catch(() => undefined);
    if (!(await p.locator('.duel-board').count())) await p.locator('.mind-recent button').first().click();
    await btn('我来说').click();
    const words = p.getByRole('textbox', { name: '你想说的话' });
    await words.fill('同一个请求重复提交不会重复下单。商品为空时会直接报错，不会写库。扣款不管出什么错，都会把订单标成付款状态未知。');
    await shot('07-我来说');
    await btn('站得住').click();
    const kinds = await settled('08-正在核对');
    console.log(kinds.join(' '));
    assert.ok(kinds.some((k) => k === 'fails' || k === 'partial'), '第三句说过头了，应当被指出来');
    await shot('09-核完');
    await p.locator('.duel-how summary').click();
    await shot('10-怎么查的');
    await btn('现场跑一遍').click();
    await p.locator('.line-run:not(.still) li.seen').first().waitFor();
    await p.waitForTimeout(1500);
    await shot('11-现场执行');
    for (const one of await p.locator('.duel-part[data-kind="holds"] > .duel-say').all()) await one.click();
    await shot('12-站得住');
    await btn('改口再说一遍').click();
    await words.fill('同一个请求编号查到旧订单时，直接返回旧订单，不会再下单。扣款时如果连接断开，会把订单标成付款状态未知，再把异常抛出去。');
    await btn('站得住').click();
    console.log((await settled()).join(' '));
    await p.getByText('上一遍').waitFor();
    await shot('13-改口之后');
    await p.setViewportSize({ width: 390, height: 844 });
    await shot('14-窄屏结果');
  }
  await p.setViewportSize({ width: 390, height: 844 });
  await btn('面试官说').click();
  await shot('15-窄屏');
  await p.goto(url);
  await p.evaluate(() => sessionStorage.clear());
  await p.goto(url);
  await shot('16-窄屏首页');
  assert.deepEqual(errors, []);
  console.log('PASS • 当场对质');
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(0, 1800));
  if (out) await p.screenshot({ path: path.join(out, 'failed.png'), fullPage: true });
  throw e;
} finally {
  await browser.close();
}
