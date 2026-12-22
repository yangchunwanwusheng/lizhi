// 对隔离的本机离线服务执行，浏览器断网用于检验错误恢复。所有材料均为虚构。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
page.setDefaultTimeout(9000);
const button = (name) => page.getByRole('button', { name, exact: true });
const field = (name) => page.getByLabel(name, { exact: true });
const select = (name) => page.getByRole('combobox', { name, exact: true });
const focused = (locator) => locator.evaluate((el) => document.activeElement === el);
const nextPlan = () => page.waitForResponse((r) => r.url().includes('/interview-plan/') && r.status() === 200);
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));

async function upload(name) {
  const chooser = page.waitForEvent('filechooser');
  await page.locator('.lz-drop').click();
  await (await chooser).setFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from('def retry(code):\n    return code == 599\n'),
  });
  await page.getByText('给这份Python代码加样例（选填）', { exact: true }).click();
}

try {
  const ready = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.llm_configured, false);
  assert.equal(ready.jiuwen_configured, false);
  await page.goto(url);
  const account = page.getByRole('dialog', { name: '账号' });
  await button('登录').click();
  assert(await focused(account.getByLabel('用户名')));
  await page.keyboard.press('Escape');
  await account.waitFor({ state: 'hidden' });
  assert(await focused(button('登录')));
  await field('粘贴链接').fill('http://example.invalid');
  await button('准备面试').click();
  await page.getByRole('alert').waitFor();
  await field('粘贴链接').fill('');
  await page.getByRole('alert').waitFor({ state: 'hidden' });
  await upload('first.py');
  await field('项目样例').fill('assert retry(599) == True');
  await button('移除first.py').click();
  await upload('second.py');
  assert.equal(await field('项目样例').inputValue(), '', '移除源码时一并清除它的样例');
  await button('移除second.py').click();
  await button('用示例项目体验').click();
  await page.locator('.agenda-open:enabled').waitFor();
  await button('体验账号').click();
  await button('退出账号').click();
  const confirm = page.getByRole('dialog', { name: '退出体验账号' });
  assert(await focused(confirm.getByRole('button', { name: '留下' })));
  await page.keyboard.press('Escape');
  await confirm.waitFor({ state: 'hidden' });
  assert(await focused(button('体验账号')));
  assert.equal(await button('体验账号').getAttribute('aria-expanded'), 'false');
  await select('实战方式').selectOption('vibe');
  await select('本场重点').selectOption('design');
  await page.locator('.agenda-open:enabled').waitFor();
  await page.getByRole('button', { name: /15分钟/ }).click();
  const hr = nextPlan();
  await select('练习轮次').selectOption('hr');
  const hrInput = (await hr).request().postDataJSON();
  assert.deepEqual(hrInput.live, { kind: 'sprint', round: 'hr', practice: 'auto', focus: 'balanced' });
  assert.equal(hrInput.profile.goal, '');
  const quick = nextPlan();
  await page.getByRole('button', { name: /3分钟/ }).click();
  assert.deepEqual((await quick).request().postDataJSON().live, {
    kind: 'challenge', round: 'technical', practice: 'auto', focus: 'balanced',
  });
  await page.getByRole('button', { name: /完整面试/ }).click();
  assert.equal(await select('本场重点').inputValue(), 'design');
  assert.equal(await select('实战方式').inputValue(), 'vibe');
  await page.locator('.agenda-open:enabled').waitFor();

  await page.context().setOffline(true);
  await button('40分钟').click();
  await page.locator('.agenda-preview [role=alert]').waitFor();
  assert(await button('开始面试').isDisabled());
  assert(await page.locator('.agenda-open').isDisabled());
  await page.context().setOffline(false);
  await button('重新安排').click();
  await page.locator('.agenda-open:enabled').waitFor();
  await page.locator('.agenda-open').click();
  await page.setViewportSize({ width: 320, height: 680 });
  assert(await page.locator('.editor-grid').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  await page.setViewportSize({ width: 390, height: 844 });
  const minutes = page.getByRole('spinbutton');
  await minutes.first().fill('');
  assert(await button('保存安排').isDisabled());
  await page.getByText(/之间的整数/).waitFor();
  const sum = await minutes.evaluateAll((fields) => fields.reduce((n, f) => n + Number(f.value), 0));
  assert.match(await page.locator('.module-editor footer').innerText(), new RegExp('已安排 ' + sum + ' / 40'));
  await button('自动分配').click();
  await button('保存安排').click();
  await button('添加项目').click();
  await button('开始面试').click();
  const name = field('项目名称').last();
  assert(await focused(name), '把焦点带到首个缺失项');
  assert(await name.evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight));
  assert.equal(await name.getAttribute('aria-invalid'), 'true');
  const projects = page.locator('.project-sheet .project');
  // 空白项目还没有改动示例。用真实存在的原文验证排序，再换个人材料检查示例清理。
  await projects.first().locator('summary').click();
  await button('下移项目').first().click();
  assert.equal(await projects.last().locator('details').evaluate((el) => el.open), true);
  await button('上移项目').last().click();
  assert.equal(await projects.first().locator('details').evaluate((el) => el.open), true);
  await name.fill('校内排班');
  assert.equal(await page.locator('[aria-invalid=true]').count(), 0);
  await page.getByText(/已移除示例源码/).waitFor();
  assert.equal(await projects.first().locator('blockquote').count(), 0);
  await button('编辑目标').click();
  await field('岗位').fill(' ');
  await button('保存档案').click();
  assert(await focused(field('岗位')));
  await field('岗位').fill(' 后端开发 ');
  await field('公司').fill(' 示例团队 ');
  await field('招聘要求').fill(' 熟悉幂等控制。\n');
  await button('开始面试').click();
  await page.locator('.lz-room h1').waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS • mobile intake, scoped examples and format, real offline retry, validation focus, trimmed start');
} finally {
  await browser.close();
}
