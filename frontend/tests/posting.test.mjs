// 招聘原文怎么写的都有。岗位和公司认得出就填，认不准留空；要求里不混进标题、公司介绍和薪资地点。
import test from 'node:test';
import assert from 'node:assert/strict';
import { posting } from '../src/product/posting.ts';

const who = (text) => { const p = posting(text); return [p.role, p.company]; };

test('公司和岗位写在第一行', () => {
  const p = posting('砚池智能（虚构公司） 大模型应用开发工程师（校招）\n岗位职责：\n1. 开发合同审阅、问答类智能体，负责检索、工具调用。\n2. 搭建评测集和回归流程。\n任职要求：\n1. 熟悉Python，会写测试。\n2. 能讲清自己做过的取舍。\n\n公司介绍：成立四年，客户主要是中小企业的法务。');
  assert.deepEqual([p.role, p.company], ['大模型应用开发工程师', '砚池智能']);
  assert.deepEqual(p.needs, ['开发合同审阅、问答类智能体，负责检索、工具调用', '搭建评测集和回归流程', '熟悉Python，会写测试', '能讲清自己做过的取舍']);
});
test('几种常见的标题写法', () => {
  assert.deepEqual(who('字节跳动 - 大模型应用算法工程师（2027届）\n职位描述\n1、负责智能体平台'), ['大模型应用算法工程师', '字节跳动']);
  assert.deepEqual(who('AI 应用开发工程师\n20-40K·15薪\n北京 1-3年 本科\n职位描述\n1、负责智能体平台'), ['AI应用开发工程师', '']);
  assert.deepEqual(who('【急招】Python后端开发工程师 | 某某科技有限公司\n岗位要求\n熟悉FastAPI'), ['Python后端开发工程师', '某某科技有限公司']);
  assert.deepEqual(who('岗位名称：智能体平台研发工程师\n公司：远山数据\n工作地点：北京\n岗位职责：负责平台研发'), ['智能体平台研发工程师', '远山数据']);
  assert.deepEqual(who('AI Engineer - Contoso\nRequirements:\n- Experience with Python'), ['AI Engineer', '']);
  assert.deepEqual(who('我们正在招聘大模型应用工程师，负责检索和评测。'), ['大模型应用工程师', '']);
});
test('城市、部门和招聘字样不当作公司', () => {
  assert.deepEqual(who('北京 大模型工程师\n岗位职责：\n负责评测'), ['大模型工程师', '']);
  assert.deepEqual(who('AI平台部-大模型工程师\n岗位职责：\n负责评测'), ['大模型工程师', '']);
  assert.deepEqual(who('校招 算法工程师（大模型方向）\n岗位职责：\n负责评测'), ['算法工程师（大模型方向）', '']);
});
test('没有标题的一段话原样算作要求，不从里面猜岗位', () => {
  assert.deepEqual(posting('负责智能体工具调用、异步任务调度与失败恢复，保障高并发下订单状态一致性。'),
    { role: '', company: '', needs: ['负责智能体工具调用、异步任务调度与失败恢复，保障高并发下订单状态一致性'] });
  assert.deepEqual(posting('熟悉Python\n负责检索服务开发\n有RAG经验优先'), { role: '', company: '', needs: ['熟悉Python', '负责检索服务开发', '有RAG经验优先'] });
  assert.deepEqual(posting('重试和去重，关注消息队列。').needs, ['重试和去重，关注消息队列'], '自己写的一句短要求也算');
  assert.deepEqual(posting('AI平台部\n20-40K·15薪\n北京 1-3年 本科').needs, [], '没有句读的短行多半是标题和条件');
  assert.deepEqual(posting(''), { role: '', company: '', needs: [] });
});
test('标题和内容写在一行、薪资地点夹在中间、介绍有好几段', () => {
  const p = posting('岗位职责：1. 负责检索；2. 负责评测\n薪资：20-40K\n关于我们\n一家做法律软件的公司。\n\n团队二十人。\n加分项\n- 有开源项目');
  assert.deepEqual(p.needs, ['负责检索', '负责评测', '有开源项目']);
});
