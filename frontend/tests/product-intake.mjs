// 仅传虚构材料。公共页面联网试验需显式开启，默认直接模拟站点响应，真实校验在后端单测覆盖。
import { chromium } from 'playwright';
import path from 'node:path';
import assert from 'node:assert/strict';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const real = process.env.PUBLIC_WEB_EXAMPLE === 'yes';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1440, height: 1020 } });
const base = 'https://careers.tencent.com/zh-cn/jobdesc.html?postId=2104460196175851520';
const extra = 'https://www.python.org/';
p.setDefaultTimeout(25000);
const button = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => button(name).click();
const errors = [];
p.on('pageerror', (e) => errors.push(e.message));
const snap = async (name) => {
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, name + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'overflow');
};
const sources = [];
let organized = 0;
p.on('request', (r) => {
  if (r.url().endsWith('/organize')) organized++;
});
p.on('response', async (r) => {
  if (r.url().endsWith('/dossiers/page')) {
    const res = await r.json();
    sources.push({ kind: res.kind, status: r.status(), chars: res.text?.length });
  }
});
const item = (name, text) => ({ name, mimeType: 'text/plain', buffer: Buffer.from(text) });
if (!real)
  await p.route('**/dossiers/page', (route) =>
    route.fulfill({
      json:
        route.request().postDataJSON().url === base
          ? {
              title: '后端开发',
              role: '后端开发',
              company: '星海科技',
              kind: 'jd',
              text: '熟悉MySQL，能够处理异步任务。\n负责订单服务。',
            }
          : { title: '公开文档', kind: 'page', text: '一个公开文档。请在此了解这项技术。' },
    }),
  );
try {
  const ready = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.llm_configured, false);
  await p.goto(url);
  await p
    .locator('input[type=file]')
    .setInputFiles([
      item(
        '简历.txt',
        '姓名：小白\n邮箱：applicant@example.invalid\n电话：13800000000\n教育经历：计算机科学与技术，本科\n技术栈：Python、PostgreSQL、Redis\n项目：订单工具\n我负责后端重试，检索由同学负责。\n结果：重放只写一条。\n项目二：异步任务平台\n个人职责：修复资源竞争。',
      ),
      item('公司资料.txt', '这是一家提供云服务的企业，主要客户群是中小开发团队。'),
    ]);
  await p.getByLabel('粘贴链接').fill('https://example.org/?token=fake');
  await click('准备面试');
  await p
    .getByRole('alert')
    .getByText(/访问令牌/)
    .or(p.getByText(/访问令牌/))
    .first()
    .waitFor({ timeout: 5000 });
  assert.equal(sources.length, 0);
  await p.getByLabel('粘贴链接').fill(base + '\n' + extra);
  await click('准备面试');
  await button('开始面试').waitFor();
  console.log('sources', sources);
  assert.equal(sources.length, 2);
  assert.ok(sources.some((r) => r.kind === 'jd' && r.status === 200));
  assert.ok(sources.some((r) => r.kind === 'page' && r.status === 200));
  assert.equal(organized, 0);
  await p.locator('.project-sheet .project').last().waitFor();
  assert.equal(await p.locator('.project-sheet .project').count(), 2);
  const firstProject = p.locator('.project-sheet .project').first();
  assert.equal(await firstProject.locator('dt:has-text("别人负责") + dd').innerText(), '检索由同学负责');
  await snap('web-prepared');
  await p.locator('.page-picker summary').click();
  await p.getByRole('button', { name: '作为项目资料', exact: true }).last().click();
  assert.equal(await p.getByLabel('你亲自完成了什么？').last().inputValue(), '');
  await click('完成编辑个人经历');
  await click('补充我的分工');
  const missingDuty = p.getByLabel('你亲自完成了什么？').last();
  assert.ok(await missingDuty.evaluate((field) => document.activeElement === field));
  await missingDuty.fill('我整理了项目资料。');
  assert.equal(await button('补充我的分工').count(), 0);
  await missingDuty.clear();
  await button('补充我的分工').waitFor();
  await click('完成编辑个人经历');
  await p.locator('.page-picker summary').click();
  const saved = p.waitForRequest((r) => r.method() === 'PUT' && r.url().includes('/dossiers/'));
  await click('保存档案');
  const data = (await saved).postDataJSON();
  assert.ok(data.company_context.includes('中小开发团队'));
  assert.ok(data.jd.length > 10);
  assert.equal(data.projects.length, 3);
  assert.ok(!/applicant@|13800000000|小白/.test(JSON.stringify(data)));
  await p.getByText(/上次保存/).waitFor();
  await p.setViewportSize({ width: 390, height: 844 });
  await snap('web-mobile');
  await p.setViewportSize({ width: 1440, height: 1020 });
  await click('编辑目标');
  const before = await p.getByLabel('招聘要求', { exact: true }).inputValue();
  await p.getByLabel('招聘链接（选填）').fill(extra);
  await click('读取岗位');
  await button('保留当前岗位').waitFor();
  await click('保留当前岗位');
  assert.equal(await p.getByLabel('招聘要求', { exact: true }).inputValue(), before);
  assert.deepEqual(errors, []);
  console.log(
    'PASS • intake, private parameters, public job & documents, 3 linked sources, no implicit attribution, protect edited JD',
    real,
  );
} catch (e) {
  console.error('failure', errors, sources);
  await snap('web-issue');
  throw e;
} finally {
  await browser.close();
}
