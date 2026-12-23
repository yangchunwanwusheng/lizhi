import test from 'node:test'
import assert from 'node:assert/strict'
import { mergeSourceLinks, publicLinks, readablePages, sourceHref } from '../src/product/sourceLinks.ts'

const bad = 'https://example.invalid/failed'
const good = 'https://example.org/job'
const repo = 'https://github.com/example/project'
const jd = { kind: 'jd', text: '负责交付', title: '交付经理' }

test('全部失败或空结果不占来源，空列表和无来源的检索摘要也不计入', () => {
  for (const page of [{kind:'list', candidates:[]}, {kind:'page', text:' '}, {kind:'search', text:'摘要', links:[]}]) {
    const pages = readablePages(page, bad)
    assert.deepEqual(mergeSourceLinks([], [], [bad], [], pages), {links:[], current:[]})
  }
})

test('保留已有七条和本轮成功的一条，失败项不挤占第八个位置', () => {
  const saved = Array.from({length:7}, (_,i) => good+i)
  const result = mergeSourceLinks(saved, [], [bad,good], [], readablePages(jd,good))
  assert.deepEqual(result.links, [...saved,good])
  assert.deepEqual(result.current, [good])
})

test('仓库、职位列表、检索参考按原始顺序保留，同一列表只占一条', () => {
  const ref = 'https://example.org/search'
  const list = readablePages({kind:'list',candidates:[jd,jd]}, good)
  const search = readablePages({kind:'search',text:'摘要',links:[{url:good}]}, ref)
  assert.equal(list.length, 2)
  assert.deepEqual(mergeSourceLinks([], [], [ref,repo,bad,good], [repo], [...list,...search]).links, [ref,repo,good])
})

test('重试失败时清理上轮网页，保留未参与的历史链接', () => {
  assert.deepEqual(mergeSourceLinks([good,bad], [bad], [bad], [], []).links, [good])
})

test('公开地址规范化，旧档案中的危险协议和带凭据链接不生成外链', () => {
  assert.deepEqual(publicLinks('https://example.org https://example.org/'), ['https://example.org/'])
  assert.equal(sourceHref(good),good)
  for (const url of ['javascript:void(0)','http://example.org','https://example.org/?token=placeholder','https://user@example.org']) {
    assert.equal(sourceHref(url),undefined)
    assert.deepEqual(readablePages({kind:'search',text:'摘要',links:[{url}]},good),[])
  }
})
