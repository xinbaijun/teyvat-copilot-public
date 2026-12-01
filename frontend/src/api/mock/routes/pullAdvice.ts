/**
 * mock：该抽谁（systems/advice.py 的 PullAdviceResult，POST /api/pull-advice）。
 * 几种状态：
 * - 默认：当期芙宁娜（推荐抽）、米提亚（已有、没练 → 先练）、两把武器；下期夜兰（官方公布，可信度中）、沃雅妮莎（主要机制未建模，可信度低）；
 * - 毕业练度：已有角色练到毕业的提升更大 →「先练比先抽更划算」，芙宁娜降成「可以抽」；
 * - 没填原石 / 纠缠之缘：只给期望抽数，没有概率和剩余；
 * - scenario.noAccount：没有账号，按一个角色都没有算；scenario.empty：卡池时间线读不了，没有候选、下期没公布；
 * - 第一次请求（同档位）走任务（体系规划冷启动），之后直接返回（缓存）。
 */
import type { AdviceCandidate, AdvicePlan, AdviceTrust, PullAdviceResult } from '../../types'
import { createJob, steps } from '../jobs'
import { route, type MockRoute } from '../router'
import { scenario } from '../state'

const HIGH: AdviceTrust = { level: 'high', label: '高', items: ['效果表：人工审核', '卡池：已确认'] }
const MID: AdviceTrust = { level: 'medium', label: '中', items: ['效果表：人工审核', '卡池：官方公布（元数据还没更新）'] }
const LOW: AdviceTrust = { level: 'low', label: '低', items: ['效果表：草稿，不参与计算', '主要机制未建模：星扩散（转换草稿，还没审核）', '卡池：官方公布（元数据还没更新）'] }
const WEAPON: AdviceTrust = { level: 'low', label: '低', items: ['武器价值没进体系规划的数值（只看是不是你角色的毕业武器）', '卡池：已确认'] }

const CUR_C = '7.2「众水的颂诗」2026-11-04 ~ 2026-11-24'
const CUR_M = '7.2「万序衍盈」2026-11-04 ~ 2026-11-24'
const CUR_W = '7.2「神铸赋形」2026-11-04 ~ 2026-11-24'
const NEXT_C = '［官方公布］7.3「浮生孰来」2026-11-25 ~ 2026-12-15'
const END = '2026-11-24T17:59:00+08:00'
const NEXT_END = '2026-12-15T14:59:00+08:00'

function odds(given: boolean, pulls: number, p: number, expected = 93, p90 = 155, end = END) {
  return {
    end, days: end === END ? 7 : 28, expected, p90, pulls: given ? pulls : null, probability: given ? p : null,
    left_expected: given ? pulls - expected : null, left_p90: given ? pulls - p90 : null,
  }
}

function cand(c: Partial<AdviceCandidate> & Pick<AdviceCandidate, 'name' | 'verdict'>): AdviceCandidate {
  return {
    kind: '角色', rarity: 5, element: '', banner: CUR_C, when: '当期', start: '2026-11-04T06:00:00+08:00', end: END, confidence: 'confirmed',
    estimated: false, owned: false, constellation: null, reasons: [], value: null, value_std: null, systems_new: [], systems_closer: [], parts: [],
    build_first: [], users: [], odds: odds(false, 0, 0), skip: { text: '', parts: [], enough: null, rerun: '', rerun_known: false }, trust: HIGH,
    ...c,
  }
}

export function pullAdviceResult(tier = 'standard', given = false, scope = 'combined'): PullAdviceResult {
  const owned = !scenario.noAccount
  const empty = scenario.empty
  const train = owned && tier === 'graduate'
  const v = owned ? 15.2 : 21.4
  const skipFurina = {
    text: owned ? '现有角色：深渊 52、剧诗 61、幽境危战 70、大世界 88（100 = 全角色最优）；深渊最弱的 12-3 下半 只有 52' : '评估范围里的关卡都还没算出得分',
    parts: owned ? ['深渊 12-1 下半 仍是 61 分（抽了 93）', '深渊 12-3 下半 仍是 52 分（抽了 88）'] : [], enough: owned ? false : null,
    rerun: '下次复刻（预测，不是官方信息）：最可能 7.6 下半（2027-05 起，这一期 14%），最早 7.6 上半', rerun_known: true,
  }
  const furina = cand({
    name: '芙宁娜', element: '水', verdict: train ? '可以抽' : '推荐抽', value: v, value_std: owned ? 12.4 : v,
    reasons: [`提升 +${v.toFixed(1)} 分，是这几期最划算的方案`,
      ...(train ? ['不过先把已有角色练到毕业练度更划算（约 +22.0，比抽这个多）：先练莫娜、迪奥娜'] : []),
      '能让超绽放成型', ...(owned ? ['深渊 12-1 下半：61 → 93（纳西妲、久岐忍、行秋、芙宁娜）', '和你已有的久岐忍、纳西妲、行秋搭配'] : [])],
    systems_new: ['超绽放'], systems_closer: ['那维莱特'],
    parts: owned ? [{ part: 'abyss:12-1 下半', before: 61, after: 93, team: ['纳西妲', '久岐忍', '行秋', '芙宁娜'] }] : [],
    build_first: train ? ['莫娜', '迪奥娜'] : [], odds: odds(given, 132, 0.743, 78, 142), skip: skipFurina,
  })
  const mitya = cand({
    name: '米提亚', element: '雷', banner: CUR_M, owned: owned, constellation: owned ? 0 : null,
    verdict: owned ? '不建议' : '不建议', value: owned ? null : 1.2, value_std: owned ? null : 1.2,
    reasons: [owned ? '你已经有了，而且练度明显不足：先练它，比再抽一个更划算' : '对你的提升只有 +1.2 分（不到 5）'],
    build_first: owned ? ['米提亚'] : [], odds: odds(given, 135, 0.751, 78, 142),
    skip: owned ? { text: '你已经有了，不抽也能用', parts: [], enough: null, rerun: '下次复刻（预测，不是官方信息）：最可能 7.6 下半（2027-05 起，这一期 14%）', rerun_known: true }
      : { ...skipFurina, parts: [] },
  })
  const yelan = cand({
    name: '夜兰', element: '水', banner: NEXT_C, when: '下期', start: '2026-11-25T06:00:00+08:00', end: NEXT_END, confidence: 'announced',
    verdict: given ? '攒着' : '可以抽', value: 9.8, value_std: 8.1, trust: MID,
    reasons: [given ? '提升 +9.8 分，但按你的资源到卡池结束抽到的概率只有 16%（先抽芙宁娜之后）' : '提升 +9.8 分，想要可以抽；不是这几期最划算的选择',
      '离芙宁娜纯水更近一步', '深渊 12-3 下半：52 → 70（胡桃、行秋、夜兰、钟离）'],
    systems_closer: ['芙宁娜纯水'], odds: odds(given, 160, 0.861, 78, 142, NEXT_END),
    skip: { ...skipFurina, parts: ['深渊 12-3 下半 仍是 52 分（抽了 70）'], rerun: '下次复刻：不知道（没有复刻历史可以参考）', rerun_known: false },
  })
  const vasna = cand({
    name: '沃雅妮莎', element: '风', banner: NEXT_C, when: '下期', start: '2026-11-25T06:00:00+08:00', end: NEXT_END, confidence: 'announced',
    verdict: '不建议', value: 2.1, value_std: 2.0, trust: LOW,
    reasons: ['对你的提升只有 +2.1 分（不到 5）', '数据不全：效果表：草稿，不参与计算；主要机制未建模：星扩散（转换草稿，还没审核）'],
    odds: odds(given, 160, 0.861, 78, 142, NEXT_END), skip: { ...skipFurina, parts: [] },
  })
  const w1 = cand({
    name: '秘星典谕', kind: '武器', banner: CUR_W, verdict: '不建议', users: owned ? ['米提亚'] : [], trust: WEAPON,
    reasons: [owned ? '是米提亚的毕业武器，但米提亚练度明显不足：先练角色，武器的提升远比不上' : '你的角色里没有人把它当毕业武器'],
    odds: odds(given, 140, 0.62, 87, 133), skip: { text: '武器不影响体系规划的结论；不抽时角色用现有武器', parts: [], enough: null, rerun: '', rerun_known: false },
  })
  const w2 = cand({ ...w1, name: '静水流涌之辉', users: [], reasons: ['你的角色里没有人把它当毕业武器'] })
  const candidates = empty ? [] : [furina, mitya, yelan, vasna, w1, w2]

  const plan = (id: string, label: string, members: string[], value: number, p: number | null, expected: number, rec = false,
    trust: AdviceTrust = HIGH): AdvicePlan => ({
    id, label, members, value, systems_new: members.includes('芙宁娜') ? ['超绽放'] : [], expected, p90: Math.round(expected * 1.6),
    probability: given && members.length ? p : null, pulls: given ? 160 : null,
    left_expected: given ? 160 - expected : null, left_p90: given ? 160 - Math.round(expected * 1.6) : null, recommended: rec, trust,
    note: rec && train ? '按估算先练已有角色更划算' : !members.length ? '资源都留着，等复刻或以后更想要的角色' : '',
    steps: members.map((n, i) => ({
      name: n, banner: n === '芙宁娜' ? CUR_C : NEXT_C, when: n === '芙宁娜' ? '当期' : '下期', end: n === '芙宁娜' ? END : NEXT_END,
      pulls: given ? (n === '芙宁娜' ? 132 : 160) : null, expected: [78, 162][i], probability: given ? [0.743, p ?? 0][i] : null,
    })),
  })
  const plans = empty ? [] : [
    plan('芙宁娜', '当期抽芙宁娜，下期不抽', ['芙宁娜'], v, 0.743, 78, true),
    plan('芙宁娜|夜兰', '当期抽芙宁娜，下期抽夜兰', ['芙宁娜', '夜兰'], v + 9.8 + 3, 0.161, 162, false, MID),
    plan('夜兰', '当期不抽，下期抽夜兰', ['夜兰'], 9.8, 0.861, 78, false, MID),
    plan('none', '都不抽（攒着）', [], 0, null, 0),
  ]
  const summary = empty ? '这几期的 UP 对你提升都不大，建议攒着；下期卡池还没公布。'
    : train ? '这几期没有特别划算的；芙宁娜、夜兰想要可以抽；米提亚你已经有了，先把它练起来；整体上先练比先抽更划算（练到档位约 +22.0）。'
      : `推荐抽芙宁娜${given ? '（按你的资源抽到概率 74%）' : ''}${owned ? '；米提亚你已经有了，先把它练起来' : ''}。`
  return {
    scope, scope_label: scope === 'combined' ? '综合' : scope === 'custom' ? '自定义' : `只看${scope}`, weights: { abyss: 0.4, theater: 0.3, stygian: 0.2, overworld: 0.1 },
    tier, tier_label: tier === 'graduate' ? '毕业练度' : '标准练度', has_account: owned, summary,
    banners: empty ? [] : [
      { label: CUR_M, kind: '角色活动祈愿', when: '当期', start: '2026-11-04T06:00:00+08:00', end: END, up5: ['米提亚'], up4: ['罗莎莉亚', '夏洛蒂', '瓦列里'], confidence: 'confirmed', estimated: false },
      { label: CUR_C, kind: '角色活动祈愿-2', when: '当期', start: '2026-11-04T06:00:00+08:00', end: END, up5: ['芙宁娜'], up4: ['罗莎莉亚', '夏洛蒂', '瓦列里'], confidence: 'confirmed', estimated: false },
      { label: NEXT_C, kind: '角色活动祈愿', when: '下期', start: '2026-11-25T06:00:00+08:00', end: NEXT_END, up5: ['夜兰', '沃雅妮莎'], up4: [], confidence: 'announced', estimated: false },
    ],
    next_known: !empty, candidates, plans,
    build_first: owned ? {
      gain: train ? 22.0 : 8.4, best_pull: v, best_name: '芙宁娜', better: train, characters: ['莫娜', '迪奥娜', '米提亚'],
      text: train ? `先练比先抽更划算：把已有角色练到毕业练度，评估范围内的得分约 +22.0，比抽最值的芙宁娜（+${v.toFixed(1)}）多。先练：莫娜、迪奥娜、米提亚`
        : `已有角色练到标准练度约 +8.4，不如抽芙宁娜（+${v.toFixed(1)}）`,
    } : null,
    watch: empty ? [] : [{ name: '神里绫华', label: '可能复刻：7.3 上半（预测 23%）', value: 12.6, trust: { ...HIGH, items: ['效果表：人工审核', '卡池：预测，不是官方信息'], level: 'low', label: '低' } }],
    resources: {
      given, pulls_now: given ? 112 : 0, text: given ? '原石 80 + 纠缠之缘 30 + 现有星辉 2 + 预计返还星辉 0 + 星尘兑换 0 + 收入估算 0 = 112 抽' : '',
      pity: owned ? '角色池已垫 40 抽，捕获明光计数最可能 A=1（按抽卡记录推断），下次小保底不歪 50.0%；武器池已垫 0 抽（来自gacha_100000001.uigf.json）' : '角色池已垫 0 抽（来自参数）',
      income: owned ? '按旅行者札记近 2 个月平均（每天约 112 原石）' : '估算：每日委托 60 + 活动、深渊、剧诗、补偿等每版本约 5,000（按 42 天一个版本摊）（没有登录米游社账号，收入按估算）',
      income_source: owned ? 'ledger' : 'estimate',
    },
    scores: owned ? [
      { id: 'abyss', label: '深渊', score: 52, score_std: tier === 'graduate' ? 80 : 63, weight: 0.4 },
      { id: 'theater', label: '剧诗', score: 61, score_std: 70, weight: 0.3 },
      { id: 'stygian', label: '幽境危战', score: 70, score_std: 76, weight: 0.2 },
      { id: 'overworld', label: '大世界', score: 88, score_std: 90, weight: 0.1 },
    ] : [],
    rules: ['已有的角色不建议再抽（只评估 0 命，补命收益不判断）；没练好的提示先练', '提升不到 5 分（相对全角色最优）：不建议',
      '提升主要来自现有角色没练好（按档位算的提升不到一半）：不建议，先练', '给了资源、到卡池结束抽到的概率不到 20%：攒着（等复刻或下一个更值的）',
      '抽卡方案（成体系 / 散抽 / 深渊够用最少）挑中的人：推荐抽；其余提升够的：可以抽',
      '没有伤害数据（只看结构）或主要机制没建模的角色，最多给「可以抽」，数字标低可信度',
      '武器：价值不进体系规划的数值；是你已有角色的毕业武器、资源够时「可以抽」，否则攒着或不建议'],
    computed_at: '2026-11-17T12:00:00+00:00', cached: false,
    sources: ['体系表 data/rules/systems.yaml（原神 BWIKI 阵容搭配整理，CC BY-NC-SA 4.0）', '保底概率 DP（gacha/planner.py，社区统计参数）',
      '复刻预测（版本日历 + 历史复刻间隔，gacha/timeline.py，不是官方信息）'],
    warnings: [
      ...(owned ? [] : ['没有账号或角色数据：按「一个角色都没有」计算，提升会偏大；登录并同步角色后更准']),
      ...(given ? [] : ['没填原石和纠缠之缘：只算期望抽数，不算到卡池结束抽到的概率']),
      ...(empty ? ['卡池时间线读不了（元数据或公告缓存缺失），没有候选', '下期卡池还没公布（元数据一般在开放前 2 天左右更新，卡池公告提前 2~5 天）；复刻预测只作参考，不进方案'] : []),
    ],
  }
}

const cache = new Set<string>()
/** 测试用：清掉「体系规划缓存」，下一次请求重新走任务。 */
export function resetPullAdviceCache() {
  cache.clear()
}

export default [
  route('POST', '/api/pull-advice', ({ body }) => {
    const tier = body.tier ?? 'standard'
    const r = body.resources ?? {}
    const given = (r.primogems ?? 0) > 0 || (r.fates ?? 0) > 0 || (r.starglitter ?? 0) > 0
    const scope = body.weights ? 'custom' : body.scope ?? 'combined'
    const out = pullAdviceResult(tier, given, scope)
    if (!body.refresh && cache.has(tier)) return { ...out, cached: true }
    cache.add(tier)
    return { job_id: createJob([...steps(['读取关卡和卡池', '估算各关卡', '配对与边际价值'], 400), { wait: 200, event: 'done', data: { result: out, warnings: [] } }]) }
  }),
] as MockRoute[]
