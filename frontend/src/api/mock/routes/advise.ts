/** mock：配队推荐（advisor/schema.py 的 Advice / TeamPlan / Build / RotationStep）。 */
import type { Advice, AdviseRequest, Build, Lineup, RotationStep, SceneResponse, TeamPlan } from '../../types'
import { createJob, steps, type MockStep } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { abyss, domain, theater } from './scenes'
import { hasAccount } from './core'

const TEAMS: { members: string[]; archetype: string; roles: Record<string, string>; unmodeled: string[] }[] = [
  { members: ['胡桃', '行秋', '夜兰', '钟离'], archetype: '胡行夜钟（蒸发）', roles: { 胡桃: '主C', 行秋: '副C', 夜兰: '副C', 钟离: '护盾' }, unmodeled: ['夜兰「破局」随时间增伤'] },
  { members: ['神里绫华', '甘雨', '申鹤', '枫原万叶'], archetype: '冰永冻', roles: { 神里绫华: '主C', 甘雨: '副C', 申鹤: '加攻', 枫原万叶: '聚怪' }, unmodeled: ['月感电'] },
  { members: ['雷电将军', '纳西妲', '菲谢尔', '久岐忍'], archetype: '', roles: { 雷电将军: '主C', 纳西妲: '副C', 菲谢尔: '副C', 久岐忍: '治疗' }, unmodeled: ['超激化细节', '月感电'] },
  { members: ['米提亚', '班尼特', '香菱', '芙宁娜'], archetype: '火国家队', roles: { 米提亚: '主C', 班尼特: '加攻', 香菱: '副C', 芙宁娜: '副C' }, unmodeled: [] },
]

function build(name: string, i: number): Build {
  const issues = i === 0 ? ['暴击率偏低（48%）', '时之沙主词条是攻击力，胡桃吃生命值'] : i === 1 ? [] : ['充能效率不足 160%']
  return {
    character: name,
    weapon: ['护摩之杖', '祭礼剑', '若水', '和璞鸢'][i % 4],
    artifacts: ['炽烈的炎之魔女 4', '绝缘之旗印 4', '昔日宗室之仪 4', '千岩牢固 4'][i % 4],
    main_stats: ['沙 生命 / 杯 火伤 / 冠 暴伤', '沙 充能 / 杯 攻击 / 冠 暴击', '沙 生命 / 杯 生命 / 冠 暴击', '沙 生命 / 杯 生命 / 冠 生命'][i % 4],
    issues,
    target: i === 0 ? '代表伤害' : i === 3 ? '生命值（充能 ≥ 1.6）' : '代表伤害',
    artifact_ids: i < 2 ? [12, 40, 7, 88, 101] : [],
    changes: i === 0 ? ['时之沙 → #12（生命值 46.6%）', '理之冠 → #101（暴击伤害 62.2%）'] : [],
    delta: i === 0 ? 0.124 : i === 1 ? 0.031 : null,
  }
}

function rotation(members: string[]): RotationStep[] {
  return [
    { character: members[3], commands: ['skill(hold)'], note: '长按 E 开盾' },
    { character: members[2], commands: ['skill', 'burst'], note: '' },
    { character: members[1], commands: ['skill', 'burst'], note: '' },
    { character: members[0], commands: ['skill', 'attack(3)', 'charge'], note: '普攻 3 段接重击，循环到 E 结束' },
    { character: members[3], commands: ['skill'], note: '补盾' },
    { character: members[0], commands: ['attack(3)', 'charge', 'burst'], note: '' },
  ]
}

function partsOf(req: AdviseRequest): { scene: SceneResponse['scene']; scores: SceneResponse['element_scores']; dv: string } {
  if (req.kind === 'stygian') fail(404, 'no_data', '源数据没有怪物，补全需要你本人本期的战绩', '到「战绩」页同步本期幽境危战')
  const v = req.kind === 'theater' ? theater() : req.kind === 'domain' ? domain(req.keyword ?? '', req.domain_type ?? '') : abyss(Number(req.floor ?? '12'))
  return { scene: v.scene, scores: v.element_scores, dv: v.scene.period }
}

/** 你本人的实战阵容（advisor/records.py）：深渊每半一队、剧诗每幕一队。 */
function lineups(req: AdviseRequest, teams: TeamPlan[]): Lineup[] {
  const lu = (part: string, members: string[], extra: Partial<Lineup> = {}): Lineup => ({
    kind: req.kind, period: '本期', schedule_id: 0, part, members, own: members, trial: [], support: [], result: '', cleared: false,
    difficulty: '', mode: '', time: '2026-11-03 21:14', unavailable: [], matched: [], ...extra,
  })
  if (req.kind === 'abyss') {
    return teams.slice(0, 4).map((t, i) => lu(t.part, TEAMS[(i + 1) % 4].members, { result: i === 2 ? '2 星' : '3 星', cleared: i !== 2 }))
  }
  if (req.kind === 'theater') {
    return [
      lu('第 1 幕', ['芙宁娜', '夜兰', '钟离', '行秋'], { result: '明星挑战 ★', cleared: true, difficulty: '卓越', matched: teams[0] ? [teams[0].part] : [] }),
      lu('第 2 幕', ['那维莱特', '芙宁娜', '茜特菈莉'], { members: ['那维莱特', '芙宁娜', '茜特菈莉', '试用·玛拉妮'], trial: ['试用·玛拉妮'], result: '明星挑战 ★', cleared: true, difficulty: '卓越' }),
      lu('第 3 幕', ['夜兰', '行秋'], { members: ['夜兰', '行秋', '好友·希格雯', '钟离'], own: ['夜兰', '行秋', '钟离'], support: ['好友·希格雯'], result: '通过', difficulty: '卓越' }),
    ]
  }
  return []
}

function plan(req: AdviseRequest, mode: 'local' | 'ai'): Advice {
  const { scene, scores, dv } = partsOf(req)
  const engine = req.engine ?? 'formula'
  const pinned = (req.teams ?? []).filter((t) => t.length)
  const teams: TeamPlan[] = scene.parts.slice(0, req.kind === 'theater' ? 4 : 6).map((p, i) => {
    const pick = pinned.length ? { ...TEAMS[0], members: pinned[i % pinned.length] } : TEAMS[(i % 2) + (Math.floor(i / 2) % 2) * 2] ?? TEAMS[i % 4]
    // AI 侧在 12-2 下半换一个成员，演示「不同」
    const invalid = mode === 'ai' && i === 5
    const members =
      mode === 'ai' && i === 3 ? [pick.members[0], '莫娜', ...pick.members.slice(2)]
        : invalid ? [...pick.members.slice(0, 3), '钟离'] : pick.members
    return {
      part: p.name,
      members,
      score: mode === 'ai' ? null : engine === 'formula' ? 42310 - i * 2133 : 86 - i * 3,
      reason:
        mode === 'ai'
          ? `这一间${p.waves.flat().some((e) => e.boss) ? '有首领' : '怪物分散'}，${members[0]}的输出窗口稳定[1]；${members[2]}提供挂水和增伤[2]。`
          : `元素适配最高的组合；${members[0]}在这间的估算伤害最高。你上期这间用的是 ${TEAMS[(i + 1) % 4].members.join('、')}，3 星，完成于 10月20日。`,
      builds: members.map((m, k) => build(m, k)),
      rotation: rotation(members),
      rotation_note: '先开盾和挂水，再进主 C 的输出窗口。',
      engine: mode === 'ai' ? '' : engine,
      archetype: pick.archetype,
      roles: Object.fromEntries(members.map((m, k) => [m, Object.values(pick.roles)[k] ?? '副C'])),
      confidence: mode === 'ai' ? null : pick.archetype ? 0.9 - pick.unmodeled.length * 0.05 : 0.5,
      unmodeled: pick.unmodeled,
      fit: mode === 'ai' || members[0] !== '胡桃' ? [] : ['胡桃 0 命：重击耗体力：一段普攻 + 重击 + 跳跃取消循环 9 次（9AZJ）',
        '行秋充能 132%，BWIKI 阵容表里最低 140%、常见 180%：大招不一定每轮都转得过来，估算 DPS 偏高；先补充能（充能沙 / 副词条 / 西风武器），转不过来时隔一轮放一次大招'],
      invalid, invalid_reason: invalid ? '钟离 不在玩家账号里' : '',
    }
  })
  const lus = lineups(req, teams)
  const usage: Record<string, number> = {}
  for (const l of lus) for (const m of l.own) usage[m] = (usage[m] ?? 0) + 1
  return {
    lineups: lus, usage,
    mode, scene: scene.title,
    data_version: mode === 'ai' ? `${dv} · 模型 example-chat · 11月9日 14:30 请求` : dv,
    element_scores: scores,
    teams,
    gaps: ['缺冰元素主 C', '缺第二个护盾角色'],
    sources:
      mode === 'ai'
        ? ['Snap.Metadata（关卡、怪物、角色）', 'genshin-db（秘境）', '大模型 openai example-chat（检索到 6 条攻略片段，引用 3 条）',
            '[1] 胡桃/攻略·阵容搭配 — 原神 BWIKI 贡献者，原神 BWIKI（6.7，CC BY-NC-SA 4.0） https://wiki.biligame.com/ys/%E8%83%A1%E6%A1%83',
            '[2] 夜兰/攻略·技能解析 — 原神 BWIKI 贡献者，原神 BWIKI（7.0，CC BY-NC-SA 4.0） https://wiki.biligame.com/ys/%E5%A4%9C%E5%85%B0',
            '[3] 深渊 12 层笔记']
        : ['Snap.Metadata（关卡、怪物、角色）', 'genshin-db（秘境）', '本地规则'],
    citations:
      mode === 'ai'
        ? [
            { n: 1, title: '胡桃/攻略·阵容搭配', text: '胡夜万班：夜兰提供稳定的水元素附着，万叶聚怪减抗，班尼特加攻。', kind: 'guide', source: '原神 BWIKI', url: 'https://wiki.biligame.com/ys/%E8%83%A1%E6%A1%83', author: '原神 BWIKI 贡献者', version: '6.7', license: 'CC BY-NC-SA 4.0', fetched: '2026-11-01', doc: '', note: '' },
            { n: 2, title: '夜兰/攻略·技能解析', text: '夜兰的破局矢在后台持续协同攻击。', kind: 'guide', source: '原神 BWIKI', url: 'https://wiki.biligame.com/ys/%E5%A4%9C%E5%85%B0', author: '原神 BWIKI 贡献者', version: '7.0', license: 'CC BY-NC-SA 4.0', fetched: '2026-11-01', doc: '', note: '' },
            { n: 3, title: '深渊 12 层笔记', text: '12-3 下半首领会周期性护盾，带一个破盾手。', kind: 'guide', source: '', url: '', author: '', version: '7.1', license: '', fetched: '', doc: '/Users/you/notes/abyss-12.md', note: '可能过时：落后当前 7.2 共 1 个版本' },
          ]
        : [],
    warnings:
      mode === 'ai'
        ? ['12-3 下半：模型推荐的队伍没通过本地校验，已标出', '模型没有给出配装细节的条目沿用本地计算的结果']
        : ['旅行者（岩）的命座按 0 命计算', '圣遗物来自 GOOD 导入（11月9日），比米游社同步旧 2 天', '12 层的 2 个怪物找不到抗性，按 10% 计算'],
  }
}

const routes: MockRoute[] = [
  route('POST', '/api/advise', ({ body }) => {
    const req = body as AdviseRequest
    if (!hasAccount()) fail(404, 'no_data', '还没同步角色，配队推荐不知道你有哪些角色。', '到「角色与配装」同步角色，或导入 GOOD 文件')
    if (req.mode === 'local') return { local: plan(req, 'local'), ai: null }
    if (scenario.noLlm) fail(400, 'llm_not_configured', '还没有配置对话模型，AI 推荐用不了。本地计算的结果不受影响。', '到「设置」填写对话模型')
    const result = req.mode === 'both' ? { local: plan(req, 'local'), ai: plan(req, 'ai') } : { local: null, ai: plan(req, 'ai') }
    const s: MockStep[] = steps(['配队推荐'], 1800, ['检索攻略、请求模型、本地校验'])
    s.push({ wait: 700, event: 'done', data: { result } })
    return { job_id: createJob(s) }
  }, 400),
  route('POST', '/api/advise/bettergi', () => new Response('// 演示用 BetterGI 战斗策略\n', { headers: { 'Content-Type': 'text/plain; charset=utf-8' } })),
]

export default routes
