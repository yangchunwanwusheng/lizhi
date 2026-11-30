/** 全站中文术语与后端枚举映射词典（彻底禁止向界面裸露内部英文枚举） */

export interface StatusStyle {
  label: string
  dot: string
  text: string
}

export const RISK_META: Record<string, StatusStyle> = {
  ghost_claim: { label: '指标待佐证', dot: '#E56B6F', text: '#F29CA0' },
  paper_armor: { label: '纸面防御', dot: '#D9A74A', text: '#E7C178' },
  vibe_blindspot: { label: 'AI 盲区', dot: '#8B7CF6', text: '#B6A8FA' },
  source_candidate: { label: '候选源码', dot: '#9898A3', text: '#C4C4CE' },
  verified_implementation: { label: '候选源码', dot: '#9898A3', text: '#C4C4CE' },
  insufficient_evidence: { label: '待补证据', dot: '#70707C', text: '#9898A3' },
  resolved: { label: '已验证攻克', dot: '#4FBC8D', text: '#7DD4AE' },
}

export function riskLabel(key: string): StatusStyle {
  return RISK_META[key] || { label: '待核验', dot: '#70707C', text: '#9898A3' }
}

export const VERDICT_META: Record<string, StatusStyle> = {
  ungraded: { label: '未评分', dot: '#9898A3', text: '#C4C4CE' },
  prediction_correct: { label: '本次预测正确', dot: '#4FBC8D', text: '#7DD4AE' },
  prediction_incorrect: { label: '本次预测有误', dot: '#D9A74A', text: '#E7C178' },
  premise_corrected: { label: '前提纠错通过', dot: '#8B7CF6', text: '#C4B5FD' },
  premise_flawed: { label: '题干前提有误', dot: '#8B7CF6', text: '#C4B5FD' },
  supported: { label: '因果推演充分', dot: '#4FBC8D', text: '#7DD4AE' },
  pass: { label: '评估通过', dot: '#4FBC8D', text: '#7DD4AE' },
  partial: { label: '部分覆盖', dot: '#D9A74A', text: '#E7C178' },
  contradicted: { label: '与代码因果矛盾', dot: '#E56B6F', text: '#F29CA0' },
  insufficient: { label: '尚缺关键推演依据', dot: '#70707C', text: '#9898A3' },
}

export function verdictLabel(key: string): StatusStyle {
  return VERDICT_META[key] || { label: '已复核', dot: '#70707C', text: '#9898A3' }
}

export const TRACK_STATUS_META: Record<string, StatusStyle> = {
  certified: { label: '已独立认证', dot: '#4FBC8D', text: '#7DD4AE' },
  needs_remediation: { label: '建议先修巩固', dot: '#E56B6F', text: '#F29CA0' },
  in_progress: { label: '认证收敛中', dot: '#D9A74A', text: '#E7C178' },
  unobserved: { label: '尚未观测', dot: '#52525C', text: '#70707C' },
}

export function trackStatusLabel(key: string): StatusStyle {
  return TRACK_STATUS_META[key] || TRACK_STATUS_META.unobserved
}

export function nodeTypeLabel(type: string): string {
  const map: Record<string, string> = {
    claim: '简历主张',
    symbol: '代码符号',
    file: '源文件',
    probe: '反事实探针',
  }
  return map[type] || '证据节点'
}

export function nodeStatusLabel(type: string, status: string): string {
  if (status === 'resolved') return '已验证攻克'
  if (type === 'file') return '源码文件'
  if (type === 'probe') return '待追问探针'
  return riskLabel(status).label
}

export function memoryCategoryLabel(cat: string): string {
  const map: Record<string, string> = {
    correction: '背景纠偏',
    weakness: '薄弱备注',
    preference: '面试偏好',
  }
  return map[cat] || '任务备注'
}

export function memoryBackendLabel(backend: string): string {
  const low = (backend || '').toLowerCase()
  if (low.includes('jiuwen')) return 'openJiuwen 记忆服务'
  return '本地任务记忆库'
}

export function traceNodeLabel(node: string): string {
  const map: Record<string, string> = {
    validate_scope: '授权边界与注入防护校验',
    stage1_draft_judge: '阶段一 · 独立初审评估',
    stage2_adversarial_critic: '阶段二 · 对抗辩护复核',
    stage3_deterministic_closure: '阶段三 · 确定性引用闭环',
    stage4_followup_planner: '阶段四 · 动态追问生成',
    bilingual_ast_scan: '双语语义分解与 AST 索引',
    ast_counterfactual_mutator: 'AST 语法树反事实变异',
    reference_tradeoff_review: '标杆架构权衡双审',
  }
  return map[node] || node
}

export function traceEngineLabel(engine: string): string {
  const low = (engine || '').toLowerCase()
  if (low.includes('guard') || low.includes('tool')) return 'openJiuwen 守卫组件'
  if (low.includes('critic')) return '独立对抗复核引擎'
  if (low.includes('judge') || low.includes('llm')) return 'openJiuwen 模型编排'
  if (low.includes('deterministic') || low.includes('closure')) return '确定性规则闭环'
  if (low.includes('ast')) return 'AST 语法分析引擎'
  return engine
}

export function executionModeLabel(mode: string): string {
  const low = (mode || '').toLowerCase()
  if (low === 'docker') return '容器隔离沙盒'
  if (low === 'local') return '本地隔离沙盒'
  if (low === 'completed' || low === 'ok') return '执行完成'
  if (low === 'timeout') return '执行超时'
  if (low === 'error' || low === 'failed') return '运行异常'
  return mode || '隔离沙盒'
}
