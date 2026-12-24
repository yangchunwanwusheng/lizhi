// 仓库读好以后预先选好对应的项目：先认链接，再认名字，对得上的不止一个就不猜。
import test from 'node:test';
import assert from 'node:assert/strict';
import { matchProject, repoLinks } from '../src/product/repoMatch.ts';

const p = (id, extra) => ({ id, name: '', contribution: '', stack: '', result: '', quote: '', ...extra });
const url = 'https://github.com/Someone/retry-kit';
const pick = (rows, link = url) => { const m = matchProject(rows, link); return m && [m.project.id, m.why]; };

test('写着同一个链接的项目排在前面，不看链接怎么写', () => {
  const other = p('b', { name: 'retry-kit' });
  assert.deepEqual(pick([other, p('a', { quote: '开源：github.com/someone/retry-kit.git，' })]), ['a', '简历里写了同一个链接']);
  assert.deepEqual(pick([other, p('a', { repository_url: 'http://www.github.com/someone/Retry-Kit/' })]), ['a', '档案里写了同一个链接']);
  assert.deepEqual(pick([p('a', { contribution: '见https://gitcode.com/x/y' })], 'https://atomgit.com/x/y'), ['a', '档案里写了同一个链接']);
});
test('没写链接时认名字，完全相同的优先', () => {
  assert.deepEqual(pick([p('a', { name: '通用重试组件 retry_kit' }), p('b', { name: '订单' })]), ['a', '名字对得上']);
  assert.deepEqual(pick([p('a', { name: '通用重试组件retry-kit' }), p('b', { name: 'Retry Kit' })]), ['b', '名字对得上']);
});
test('对不上或者拿不准就交给本人选', () => {
  assert.equal(pick([p('a', { name: '订单助手' })]), undefined, '只有一个项目也不替他认');
  assert.equal(pick([p('a', { quote: url }), p('b', { quote: url })]), undefined);
  assert.equal(pick([p('a', { name: 'go语言练习' })], 'https://github.com/x/go'), undefined, '太短的名字不算');
  assert.equal(pick([p('a', { quote: url + '-old' })]), undefined);
});
test('从简历正文里找出公开仓库，按出现的先后，不重复', () => {
  const cv = '代码：https://github.com/invl/retry，另见github.com/Invl/Retry.git和 https://www.gitcode.com/a/b/blob/main/x.py。';
  assert.deepEqual(repoLinks(cv), ['https://github.com/invl/retry', 'https://atomgit.com/a/b']);
  assert.deepEqual(repoLinks(cv, ['https://atomgit.com/a/b']), ['https://github.com/invl/retry']);
  assert.deepEqual(repoLinks(cv + ' ' + url, ['https://github.com/INVL/retry/', 'https://gitcode.com/a/b.git']), [url]);
});
test('个人主页、平台页面和代码片段不当作仓库', () => {
  assert.deepEqual(repoLinks('主页https://github.com/invl 片段https://gist.github.com/invl/0a1b https://github.com/topics/python https://example.com/a/b notgithub.com/a/b'), []);
});
