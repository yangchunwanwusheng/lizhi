/** 脑内代码的浏览器走查：猜错会定位到行并进入错位清单，猜对能看到可以放心说的话。 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const out = process.env.EVIDENCE_DIR;
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:18963/';
const CODE = `import asyncio


async def ask_model(client, question, attempts=3):
    """调用模型，超时才重试。"""
    for attempt in range(attempts):
        try:
            return await client.complete(question, timeout=10)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2 ** attempt)
`;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
const errors = [];
p.on('pageerror', (error) => errors.push(error.message));
p.on('response', (res) => { if (res.status() >= 500) errors.push(res.status() + ' ' + res.url()); });
p.setDefaultTimeout(20000);
const btn = (name) => p.getByRole('button', { name, exact: true });
const shot = async (name) => {
  await p.waitForTimeout(350);
  if (out) await p.screenshot({ path: path.join(out, name + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' 横向溢出');
};
/** 抱着“任何异常都会重试”这种误解来答题。其余地方他都清楚，包括超时参数和等待时间。 */
async function believeAllErrorsRetry() {
  for (let i = 0; i < 7; i++) {
    if (await p.locator('.mind-reveal').count()) return;
    const when = await p.locator('.mind-when').innerText();
    const options = p.locator('.mind-option:not(.plain)');
    const texts = await options.allInnerTexts();
    const attempts = Number(/attempts\s*是\s*(\d+)/.exec(when)?.[1] ?? 3);
    const once = /第1次调用\s*client\.complete\s*抛出/.test(when);
    const failing = !once && /client\.complete\s*(每次都)?抛出|没有响应/.test(when);
    const want = failing ? attempts : once && attempts > 1 ? 2 : 1;
    const rounds = /连续调用两次/.test(when) ? 2 : 1;
    const fits = (text) => {
      const calls = (text.match(/client\.complete/g) || []).length, waits = (text.match(/等待/g) || []).length;
      const ends = failing || (once && attempts === 1) ? /抛出/.test(text) : /返回/.test(text);
      return calls === want * rounds && waits === (want - 1) * rounds && ends;
    };
    let pick = texts.findIndex((t) => fits(t) && /timeout=10/.test(t));
    if (pick < 0) pick = texts.findIndex(fits);
    const count = await p.locator('.mind-count').innerText();
    if (process.env.VERBOSE) console.log(i + 1, when.replace(/\n/g, '，'), '→', pick);
    if (pick < 0) await p.locator('.mind-option.plain').click();
    else await options.nth(pick).click();
    if (i === 0) await shot('03-选中');
    await btn('就是它').click();
    await p.waitForFunction((old) => document.querySelector('.mind-reveal') || document.querySelector('.mind-count')?.innerText !== old, count);
  }
}
try {
  await p.goto(url);
  await p.getByRole('button', { name: /60秒猜一段代码/ }).waitFor();
  await shot('00-首页');
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('00-首页窄屏');
  await p.setViewportSize({ width: 1440, height: 940 });
  await p.getByRole('button', { name: /60秒猜一段代码/ }).click();
  // 示例没见过，先读一遍再盖住。题面用随产品附带的口语版，执行记录随时能打开。
  await p.getByRole('heading', { name: '先读一遍，觉得看懂了再开始' }).waitFor();
  await shot('00-先读一遍');
  await btn('看懂了，盖住开始猜').click();
  await p.getByText('这个函数会怎么做？').waitFor();
  await p.locator('.mind-scene').waitFor();
  assert.equal(await p.locator('.mind-when').count(), 0);
  await btn('看执行记录').click();
  await p.locator('.mind-when').waitFor();
  assert.match(await p.locator('.mind-code pre').innerText(), /^(async )?def [^\n]*:$/, '代码要盖住，只留签名');
  await shot('00-示例第一题');
  await btn('换一个函数').click();
  await p.getByRole('heading', { name: '你以为的代码，和它真正做的事' }).waitFor();
  await shot('01-入口');
  await p.getByRole('textbox', { name: 'Python代码' }).fill(CODE);
  await p.locator('.mind-functions label').first().waitFor();
  await btn('开始猜').click();
  await p.getByText('这个函数会怎么做？').waitFor();
  await shot('02-第一题');
  await believeAllErrorsRetry();
  await p.locator('.mind-reveal').waitFor();
  await shot('04-揭晓');
  assert.match(await p.locator('.mind-reveal h1').innerText(), /第9行.*不一样/);
  assert.match(await p.locator('.mind-lines [data-side="mine"]').innerText(), /except Exception:/);
  assert.match(await p.locator('.mind-lines [data-side="real"]').innerText(), /except TimeoutError:/);
  {
    await btn('两版一起跑').click();
    await p.locator('.line-run').nth(1).waitFor();
    await p.waitForTimeout(5600);
    await shot('05-两版重跑');
    await p.getByRole('button', { name: /是我记错了/ }).click();
    await p.getByText('已记进错位清单').waitFor();
    await btn('换一个函数').click();
    await p.locator('.gap-list li').first().waitFor();
    await shot('06-错位清单');
    await btn('先练一次').click();
    await p.getByText('换个函数再验同一类').waitFor();
    await shot('07-换题再验');
    await p.reload();
    await p.getByText('换个函数再验同一类').waitFor();
  }
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('08-窄屏答题');
  // 键盘可以走完一题：方向键选，回车提交
  await p.locator('.mind-option input').first().focus();
  await p.keyboard.press('ArrowDown');
  await p.keyboard.press('Tab');
  await p.keyboard.press('Enter');
  await p.waitForFunction(() => document.querySelector('.mind-reveal') || /第2题/.test(document.querySelector('.mind-count')?.innerText || ''));
  await btn('脑内代码').click();
  await p.getByRole('heading', { name: '你以为的代码，和它真正做的事' }).waitFor();
  await p.getByRole('heading', { name: '手边没有代码？拿这些试试' }).waitFor();
  await shot('09-窄屏入口');
  // 示例项目带有源码，入口应当直接列出它的函数
  await p.setViewportSize({ width: 1440, height: 940 });
  await btn('面试准备').click();
  await btn('用示例项目体验').click();
  await btn('开始面试').waitFor();
  await btn('找错位').click();
  await btn('猜我自己的代码').click();
  await p.getByRole('heading', { name: '示例项目里值得先看的函数' }).waitFor();
  assert.ok(await p.locator('.mind-shelf.wide button').count() >= 3);
  await shot('10-项目函数');
  assert.deepEqual(errors, []);
  console.log('PASS • 脑内代码');
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(0, 1200));
  if (out) await p.screenshot({ path: path.join(out, 'failed.png'), fullPage: true });
  throw e;
} finally {
  await browser.close();
}
