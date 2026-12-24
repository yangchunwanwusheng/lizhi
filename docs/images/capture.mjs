/** 重截README用的图。先启动一个没配密钥的实例，再在仓库根目录运行：
 *  node docs/images/capture.mjs http://127.0.0.1:18962/
 *  用本机的Edge。换浏览器就设BROWSER_CHANNEL，例如chrome。 */
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(new URL('../../frontend/package.json', import.meta.url))('playwright');
const here = path.dirname(fileURLToPath(import.meta.url));
const url = process.argv[2] || 'http://127.0.0.1:18962/';
const CODE = `import asyncio


async def call_model(client, payload, attempts=3):
    for attempt in range(attempts):
        try:
            return await client.post("/v1/chat", json=payload, timeout=10)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2**attempt)
`;

/** 抱着“出错就会重试”来答：凡是失败的情形，都选重试满三次的那一项。 */
async function answer(p) {
  for (let i = 0; i < 7 && !(await p.locator('.mind-reveal').count()); i++) {
    const count = await p.locator('.mind-count').innerText();
    const twice = /连续调用两次/.test(await p.locator('.mind-when').innerText()) ? 2 : 1;
    const options = p.locator('.mind-option:not(.plain)');
    const texts = await options.allInnerTexts();
    const pick = texts.findIndex((t) => (t.match(/client\.post/g) || []).length === 3 * twice && (t.match(/等待/g) || []).length === 2 * twice && /抛出/.test(t));
    if (pick < 0) throw new Error('题目变了，更新这里的答法');
    await options.nth(pick).click();
    await p.getByRole('button', { name: '就是它', exact: true }).click();
    await p.waitForFunction((old) => document.querySelector('.mind-reveal') || document.querySelector('.mind-count')?.innerText !== old, count);
  }
}

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
try {
  for (const theme of ['light', 'dark']) {
    const context = await browser.newContext({ viewport: { width: 1360, height: 860 }, colorScheme: theme });
    const p = await context.newPage();
    p.setDefaultTimeout(40000);
    const btn = (name) => p.getByRole('button', { name, exact: true });
    const shot = async (name) => {
      await p.waitForTimeout(600);
      await p.screenshot({ path: path.join(here, `${name}-${theme}.png`) });
    };

    await p.goto(url);
    await p.getByRole('button', { name: /60秒猜一段代码/ }).click();
    await btn('看懂了，盖住开始猜').click();
    await btn('换一个函数').click();
    await p.getByRole('textbox', { name: 'Python代码' }).fill(CODE);
    await p.locator('.mind-functions label').first().waitFor();
    await btn('开始猜').click();
    await p.getByText('这个函数会怎么做？').waitFor();
    await answer(p);
    await p.locator('.mind-reveal').waitFor();
    await shot('mind');

    await p.goto(url);
    await p.evaluate(() => sessionStorage.clear());
    await p.goto(url);
    await p.getByRole('button', { name: /听面试官说错一句/ }).click();
    for (let i = 0; i < 8; i++) {
      await btn('是这样').click();
      await p.locator('.duel-reveal').waitFor();
      if (await p.locator('.duel-reveal[data-right="false"]').count()) break;
      await p.locator('.duel-reveal .lz-primary').click();
    }
    await shot('duel');

    await p.goto(url);
    await p.evaluate(() => sessionStorage.clear());
    await p.goto(url);
    await p.getByRole('button', { name: /听别人怎么转述你/ }).click();
    await btn('3件').click();
    await btn('请他们听').click();
    await p.locator('.echo-result[data-state="done"]').waitFor();
    await shot('echo');
    await context.close();
  }
} finally {
  await browser.close();
}
