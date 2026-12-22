// 仅在隔离的本机离线实例执行。演示资料、用户名和口令全为临时生成。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
const base = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(base).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage();
p.setDefaultTimeout(15000);
const button = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => button(name).click();
const errors = [];
p.on('pageerror', (e) => errors.push(e.message));
try {
  const ready = await (await p.request.get(new URL('/api/system/ready', base).href)).json();
  assert.ok(!ready.llm_configured && !ready.jiuwen_configured);
  await p.goto(base);
  await click('粘贴经历或填写意向岗位');
  await p.getByLabel('目标公司').fill('星海技术团队');
  await p.getByLabel('目标岗位').fill('后端开发');
  await p.getByPlaceholder(/项目背景/).fill('我负责订单服务的幂等处理和任务重试。');
  await click('实战练习');
  await p.locator('#wb-task').waitFor();
  await click('面试准备');
  assert.equal(await p.getByLabel('目标公司').inputValue(), '星海技术团队');
  await click('准备面试');
  await click('保存档案');
  await p.getByText(/上次保存/).waitFor();
  await p.getByPlaceholder(/检索由队友负责/).fill('队友负责检索。');
  await p.getByText(/有未保存的修改/).waitFor();
  await click('注册并保留练习');
  const credentials = { username: 'qa-' + randomUUID().slice(0, 10), password: randomUUID() };
  async function fill() {
    const d = p.getByRole('dialog', { name: '账号' });
    await d.getByLabel('用户名').fill(credentials.username);
    await d.getByLabel('密码').fill(credentials.password);
  }
  await fill();
  const converted = p.waitForResponse((r) => r.url().endsWith('/auth/claim'));
  await click('注册并保留');
  assert.equal((await converted).status(), 201);
  assert.equal(await p.getByPlaceholder(/检索由队友负责/).inputValue(), '队友负责检索。');
  await click('保存档案');
  await p.getByText(/上次保存/).waitFor();
  await click(credentials.username);
  await click('退出账号');
  await button('登录').waitFor();
  await click('登录');
  await fill();
  await p.getByRole('dialog', { name: '账号' }).getByRole('button', { name: '登录', exact: true }).click();
  await button(credentials.username).waitFor();
  await click('我的投递');
  await p.locator('.lz-target').first().waitFor();
  assert.match(await p.locator('.lz-target').first().innerText(), /星海技术团队/);
  await click('查看档案');
  assert.equal(await p.getByPlaceholder(/检索由队友负责/).inputValue(), '队友负责检索。');
  assert.deepEqual(errors, []);
  console.log('PASS • draft survives navigation, guest registration, updated data, logout, relogin');
} catch (e) {
  console.log('account-flow failure', errors);
  throw e;
} finally {
  await browser.close();
}
