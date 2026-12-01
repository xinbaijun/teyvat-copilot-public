/** mock：战绩（service/records.py 的 RecordView）。本期幽境危战返回「战绩未公开」错误，演示一类失败只影响该标签页。 */
import type { AbyssView, IndexView, RecordsSyncResult, RecordView, StygianView, TheaterView } from '../../types'
import { ago, dayAt } from '../fixtures'
import { createJob, CAPTCHA_DEMO, steps, type MockStep } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { noteExtras } from './today'

const PERIODS = [124, 123]

const m = (name: string, level: number | null = 90, trial = false, support = false) => ({ name, level, trial, support })
const TEAM_A = [m('胡桃'), m('行秋'), m('夜兰'), m('钟离')]
const TEAM_B = [m('神里绫华'), m('甘雨'), m('申鹤', 80), m('枫原万叶')]
const nv = (name: string, value: number) => ({ name, value: String(value) })

function abyss(period: number): AbyssView {
  const prev = period < 124
  const floors = [9, 10, 11, 12].map((index) => ({
    index, star: index === 12 && !prev ? 8 : 9, max_star: 9,
    chambers: [1, 2, 3].map((c) => ({
      index: c, star: index === 12 && c === 3 && !prev ? 2 : 3, max_star: 3,
      time: dayAt(-20 + c, 21, 10 + c * 2),
      halves: [{ index: 1, members: c === 2 ? TEAM_B : TEAM_A }, { index: 2, members: c === 2 ? TEAM_A : TEAM_B }],
    })),
  }))
  return {
    max_floor: '12-3', total_star: prev ? 36 : 35, battle_count: 13, win_count: 12,
    deep_reached: true, floor_star: floors.reduce((s, f) => s + f.star, 0), floor_max_star: floors.length * 9,
    ranks: {
      出战最多: [nv('胡桃', 18)], 击破最多: [nv('甘雨', 64)], 最强一击: [nv('胡桃', 182340)],
      承受伤害: [nv('钟离', 98213)], 元素战技: [nv('行秋', 52)], 元素爆发: [nv('夜兰', 23)],
    },
    floors,
  }
}

function theater(): TheaterView {
  return {
    difficulty: '困难模式', best_round: 10, stars: 10, flowers: 9, max_damage: nv('胡桃', 268431), total_time: 1820,
    rounds: Array.from({ length: 10 }, (_, i) => ({
      index: i + 1, medal: i % 4 !== 3,
      members: [m(i % 2 ? '芙宁娜' : '胡桃'), m('行秋', 90, i === 3), m('班尼特', 90, false, i === 5), m(i % 3 ? '钟离' : '莫娜', 90, i % 3 === 0)],
      enemies: [{ name: i % 2 ? '深渊咏者·紫电' : '遗迹守卫', value: 'Lv95' }, { name: '丘丘岩盔王', value: 'Lv95' }],
    })),
  }
}

function stygian(): StygianView {
  return {
    single: { difficulty: 5, time: 412 },
    multi: { difficulty: 4, time: 655 },
    bosses: [
      { mode: '单人', name: '第一关', boss: '实验性场力发生装置', level: 100, tags: ['护盾', '冰抗性提升'], time: 128, members: ['胡桃', '行秋', '夜兰', '班尼特'], best_hit: nv('胡桃', 214330), top_damage: nv('胡桃', 1820450) },
      { mode: '单人', name: '第二关', boss: '吞星之鲸', level: 100, tags: ['水元素附着'], time: 164, members: TEAM_B.map((x) => x.name), best_hit: nv('神里绫华', 168020), top_damage: nv('甘雨', 1532210) },
      { mode: '联机', name: '第一关', boss: '深黯魇语之主', level: 100, tags: ['夜魂'], time: 120, members: ['雷电将军', '纳西妲', '芙宁娜', '钟离'], best_hit: nv('雷电将军', 99230), top_damage: nv('纳西妲', 1210100) },
    ],
  }
}

const area = (region: string, percent: number) => ({ region, percent })
const boss = (name: string, kills: number) => ({ name, kills })
const off = (name: string, level: number, locked = false) => ({ name, level, locked })

function index(): IndexView {
  return {
    nickname: '旅行者', level: 60, active_days: 1288, achievements: 1102, characters: 52, full_fetter: 21, spiral_abyss: '12-3',
    waypoints: 412, domains: 58,
    regions: [
      { id: 1, name: '蒙德', percent: 100, reputation: 8, statue: 10, offerings: [], children: [],
        areas: [area('坠星山谷', 100), area('风啸山坡', 100), area('苍风高地', 100), area('明冠山地', 100)],
        bosses: [boss('无相之雷', 94), boss('无相之风', 33), boss('急冻树', 43)] },
      { id: 3, name: '龙脊雪山', percent: 100, reputation: null, statue: null, offerings: [off('忍冬之树', 12)], children: [], areas: [], bosses: [boss('无相之冰', 21)] },
      { id: 4, name: '稻妻', percent: 96, reputation: 10, statue: 10, offerings: [off('神樱眷顾', 50)], children: [],
        areas: [area('鸣神岛', 100), area('神无冢', 94), area('八酝岛', 95), area('清籁岛', 92), area('海祇岛', 97), area('鹤观', 98)],
        bosses: [boss('雷音权现', 12), boss('黄金王兽', 9)] },
      { id: 6, name: '层岩巨渊', percent: 100, reputation: null, statue: null, offerings: [off('流明石触媒', 10)],
        children: [area('层岩巨渊·地下矿区', 100)], areas: [], bosses: [boss('遗迹巨蛇', 14)] },
      { id: 20, name: '至冬', percent: 7.9, reputation: 1, statue: 1,
        offerings: [off('影域解析装置', 0, true), off('特普洛绿洲', 0, true)], children: [],
        areas: [area('古兽冰原', 7.9), area('新基捷城', 0)], bosses: [boss('不灭衍生造物', 0)] },
    ],
    home: { level: 10, comfort: 17540, comfort_name: '广夏细旃', items: 611, visits: 6, realms: ['罗浮洞', '翠黛峰', '清琼岛'] },
    fetters: [
      { level: 10, count: 21, names: ['胡桃', '行秋', '钟离', '夜兰'] },
      { level: 8, count: 6, names: ['甘雨', '申鹤'] },
      { level: 4, count: 25, names: ['迪奥娜'] },
    ],
    note: scenario.empty ? null : noteExtras(),
    oculi: { 风神瞳: 66, 岩神瞳: 131, 雷神瞳: 181, 草神瞳: 271, 水神瞳: 271, 火神瞳: 223 },
    chests: { 华丽的宝箱: 1832, 珍贵的宝箱: 621, 精致的宝箱: 2410, 普通的宝箱: 3518, 奇馈宝箱: 96 },
    exploration: [
      { region: '蒙德', percent: 100 }, { region: '璃月', percent: 98 }, { region: '稻妻', percent: 96 }, { region: '须弥', percent: 92 },
      { region: '枫丹', percent: 88 }, { region: '纳塔', percent: 71 }, { region: '层岩巨渊·地下矿区', percent: 100 }, { region: '渊下宫', percent: 94 },
    ],
  }
}

const TITLES: Record<string, string> = { abyss: '深境螺旋', theater: '幻想真境剧诗', stygian: '幽境危战', index: '个人主页' }

function envelope(kind: string, view: Partial<Pick<RecordView, 'abyss' | 'theater' | 'stygian' | 'index'>>, schedule = 124): RecordView {
  return {
    kind, title: TITLES[kind], schedule_id: schedule, start: dayAt(-25), end: dayAt(5, 3, 59), fetched_at: ago(180),
    periods: kind === 'index' ? [] : PERIODS, has_data: true, abyss: null, theater: null, stygian: null, index: null, data: {}, ...view,
  }
}

const routes: MockRoute[] = [
  route('GET', '/api/records/:kind', ({ params, query }) => {
    if (scenario.empty) fail(404, 'no_data', '还没有战绩')
    const period = /123|上期/.test(query.period ?? '') ? 123 : 124
    switch (params.kind) {
      case 'abyss': return envelope('abyss', { abyss: abyss(period) }, period)
      case 'theater': return envelope('theater', { theater: theater() }, period)
      case 'stygian':
        // 本期失败（演示一类失败只影响该标签页）；上期有数据
        if (period === 123) return envelope('stygian', { stygian: stygian() }, 123)
        return fail(502, 'upstream_error', '米游社返回：战绩未公开。在米游社 App 里打开『在战绩页面展示』后再试')
      case 'index': return envelope('index', { index: index() }, 0)
      default: return fail(404, 'no_data', `没有这类战绩：${params.kind}`)
    }
  }),
  route('POST', '/api/records/sync', ({ body }) => {
    const kinds: string[] = (body.kinds as string[] | undefined)?.length ? body.kinds : ['abyss', 'theater', 'stygian', 'index']
    const out: MockStep[] = steps(['战绩'], 800)
    if (scenario.captcha) out.push({ wait: 500, event: 'captcha', data: CAPTCHA_DEMO })
    const result: RecordsSyncResult = {
      uid: '100000001', saved: kinds.filter((k) => k !== 'stygian').map((k) => TITLES[k]),
      errors: kinds.includes('stygian') ? ['幽境危战：米游社返回战绩未公开'] : [],
    }
    if (kinds.includes('stygian')) out.push({ wait: 300, event: 'log', data: { level: 'warning', message: '  没拉到 幽境危战：米游社返回战绩未公开' } })
    out.push({ wait: 600, event: 'done', data: { result, warnings: [] } })
    return { job_id: createJob(out) }
  }),
]

export default routes
