/** mock：今日简报（briefing/today.py 的 Briefing）。 */
import type { Briefing, EventBlock, EventRow, GachaBlock, NoteExtras, NoticeBlock } from '../../types'
import { ACCOUNTS, ago, dayAt, iso, NOW } from '../fixtures'

const daysAgoIso = (d: number) => ago(d * 24 * 60)
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { currentAccount, hasAccount, noteSample } from './core'

function weekday(): number {
  // 游戏日：凌晨 4 点换日（北京时间）
  const d = new Date(Date.now() + 8 * 3600_000 - 4 * 3600_000)
  return ((d.getUTCDay() + 6) % 7) + 1
}

/** 便笺里的历练点、每周活跃、魔神任务（briefing/today.py 的 NoteExtras） */
export function noteExtras(): NoteExtras {
  return {
    fetched_at: ago(20),
    attendance: { stored: 3.5, total: 4, claimed: 1, claimable: 1, progress: [2000, 2000, 500, 0] },
    week: { current: 2, total: 5, period_current: 1, period_total: 8, days: [1, 2] },
    quests: [
      { chapter: '第三章 第二幕', title: '千朵玫瑰带来的黎明', status: '进行中' },
      { chapter: '第七章 第一幕', title: '无神怜爱的雪国', status: '进行中' },
    ],
    quests_open: true, mainline_done: false, interchapter_done: false,
  }
}

function gacha(): GachaBlock {
  if (scenario.empty) {
    return { error: '还没有抽卡记录：登录米游社后可以直接拉取，也可以导入 UIGF 文件', warnings: [], rows: [], last: '', source: '' }
  }
  const row = (gacha_type: string, name: string, pity: number, guaranteed: boolean | null, soft: number, hard: number, total: number) =>
    ({ gacha_type, name, pity, pity4: pity % 10, total, guaranteed, soft, hard, to_soft: Math.max(soft - pity, 0), to_hard: Math.max(hard - pity, 0) })
  return {
    error: '', warnings: [], last: ago(60 * 26), source: `拉取于 ${ago(60 * 25).slice(0, 16).replace('T', ' ')}`,
    rows: [
      row('301', '角色活动祈愿', 47, true, 74, 90, 812),
      row('302', '武器活动祈愿', 66, null, 63, 77, 230),
      row('200', '常驻祈愿', 12, null, 74, 90, 310),
      row('500', '集录祈愿', 0, null, 74, 90, 0),
    ],
  }
}

function notices(): NoticeBlock {
  const n = (title: string, category: string, label: string, start: string, end: string, extra: Partial<NoticeBlock['rows'][number]> = {}) =>
    ({ title, category, label, start, end, window_start: null, window_end: null, state: '', days_left: null, ...extra })
  return {
    error: '', warnings: [], version: '7.2', version_end: dayAt(35, 6),
    maintenance: [
      n('《原神》11月14日停服维护预告', 'maintenance', '维护预告', dayAt(-1, 12), dayAt(3, 11), { window_start: dayAt(3, 6), window_end: dayAt(3, 11), state: 'upcoming', days_left: 3 }),
    ],
    rows: [
      n('游戏更新修复与优化说明', 'fix', '修复与优化', dayAt(-7, 8), dayAt(35, 6)),
      n('「坏灭肇始之时」7.2版本更新说明', 'update', '版本更新说明', dayAt(-7, 7), dayAt(35, 6), { window_start: dayAt(-7, 6), window_end: dayAt(-7, 11), state: 'done' }),
    ],
    pinned: [
      n('《原神》防沉迷系统说明', 'pinned', '常驻说明', '2021-08-31T00:00:00+08:00', '2035-07-31T00:00:00+08:00'),
      n('《原神》玩家社区一览', 'pinned', '常驻说明', '2020-09-09T00:00:00+08:00', '2035-10-31T00:00:00+08:00'),
    ],
  }
}

/** 活动（briefing/today.py 的 EventBlock）：剩余时间、奖励（米游社活动日历 / 官方公告正文）、完成情况、快结束提醒 */
function events(): EventBlock {
  const secs = (t: string) => Math.max(0, Math.round((new Date(t).getTime() - Date.now()) / 1000))
  const ev = (title: string, start: string, end: string, extra: Partial<EventRow> = {}): EventRow => {
    const upcoming = new Date(start).getTime() > Date.now()
    const s = secs(upcoming ? start : end)
    const endingSoon = !upcoming && s < 3 * 86400
    const row: EventRow = {
      title, start, end, days_left: Math.floor(s / 86400), seconds_left: s, rewards: [], rewards_source: '', finished: null, progress: '',
      source: '官方公告', ending_soon: endingSoon, remind: false, ...extra,
    }
    row.remind = row.ending_soon && row.finished !== true
    return row
  }
  const synced = !scenario.empty
  return {
    error: '', warnings: [],
    calendar_at: synced ? ago(90) : null,
    calendar_note: synced ? '' : '还没同步米游社活动日历（点「刷新」会一起拉），完成情况未知，只按时间提醒',
    ongoing: [
      ev('「流光拾遗之日」', dayAt(-5), dayAt(1, 3, 59), synced
        ? { finished: false, rewards: ['原石×420', '摩拉×120000', '大英雄的经验×20'], rewards_source: '米游社活动日历' }
        : { rewards: ['原石×420', '摩拉'], rewards_source: '官方公告正文' }),
      ev('「谜境悬兵」', dayAt(-2), dayAt(12, 3, 59), synced ? { finished: true, rewards: ['原石×300'], rewards_source: '米游社活动日历' } : {}),
      ...(synced ? [ev('限时探索：微光之岛', dayAt(-3), dayAt(2, 3, 59), { finished: false, progress: '探索 45%', source: '米游社活动日历' })] : []),
    ].sort((a, b) => a.end.localeCompare(b.end)),
    upcoming: [ev('「星夜行旅图」', dayAt(2, 10), dayAt(16, 3, 59))],
  }
}

export function briefing(uid = '100000001', account = '小号'): Briefing {
  const note = noteSample()
  return {
    account, uid, now: iso(NOW()), weekday: weekday(),
    note: scenario.noteError
      ? { error: '没拿到实时便笺：这个账号还没登录米游社', warnings: [], note: null, extras: null }
      : { error: '', warnings: [], note: { ...note, uid }, extras: noteExtras() },
    domains: {
      error: '', warnings: [], weekday: weekday(),
      rows: [
        { domain: '华光之院', kind: '天赋', materials: ['「勤劳」的哲学'], characters: ['胡桃', '夜兰'], sources: ['养成计划', '推荐队伍'] },
        { domain: '塞西莉亚苗圃', kind: '武器', materials: ['高塔孤王的碎梦'], characters: ['护摩之杖'], sources: ['养成计划'] },
      ],
    },
    plan: scenario.empty
      ? { error: '', warnings: [], plan: '', entries: 0, gaps: [], gap_count: 0, total_resin: 0, days: 0, resin_now: null, runs_now: 0, world_level: 8, weekly_runs: 0, weekly_left: null, weekly_max: 3, weekly_hint: '' }
      : {
          error: '', warnings: ['圣遗物不计入体力（没有确定的目标）'], plan: '深渊', entries: 3,
          gaps: ['「勤劳」的哲学 缺 9', '大英雄的经验 缺 21', '摩拉 缺 62 万', '高塔孤王的碎梦 缺 4', '鬼兜虫 缺 18'],
          gap_count: 9, total_resin: 1240, days: 7, resin_now: note.resin, runs_now: 6,
          world_level: 8, weekly_runs: 3, weekly_left: 2, weekly_max: 3, weekly_hint: '本周还剩 2 次周本半价，还要打 3 次周本：2 次按半价 30 体力，1 次按 60 体力（只打半价的话还要再等 1 周）',
        },
    banners: {
      error: '', warnings: ['官方公告拿不到，只显示元数据里的卡池（11月9日 14:20 的缓存）'],
      current: [
        { kind: '角色活动祈愿', name: '炽焰的归途', version: '7.2', up5: ['米提亚'], up4: ['班尼特', '香菱', '行秋'], start: dayAt(-7, 6), end: dayAt(13, 14, 59), days_left: 13, confidence: 'confirmed', estimated: false, source: 'Snap.Metadata' },
        { kind: '角色活动祈愿-2', name: '静水流涌之境', version: '7.2', up5: ['芙宁娜'], up4: ['班尼特', '香菱', '行秋'], start: dayAt(-7, 6), end: dayAt(13, 14, 59), days_left: 13, confidence: 'confirmed', estimated: false, source: 'Snap.Metadata' },
        { kind: '武器活动祈愿', name: '神铸赋形', version: '7.2', up5: ['静水流涌之辉', '秘星典谕'], up4: [], start: dayAt(-7, 6), end: dayAt(13, 14, 59), days_left: 13, confidence: 'confirmed', estimated: false, source: 'Snap.Metadata' },
      ],
      upcoming: [],
    },
    events: events(),
    challenges: {
      error: '', warnings: [],
      rows: [
        { kind: 'abyss', title: '深境螺旋 第 124 期', period: '2026-10-16 ~ 2026-11-15', schedule_id: 124, days_left: 5, error: '',
          record: scenario.empty ? '' : '最深 12-3 · 深境 ★34/36', record_at: scenario.empty ? '' : ago(180), synced_at: scenario.empty ? '' : ago(180) },
        { kind: 'theater', title: '幻想真境剧诗 第 18 期', period: '2026-11-01 ~ 2026-12-01', schedule_id: 18, days_left: 20, error: '',
          record: '', record_at: '', synced_at: scenario.empty ? '' : daysAgoIso(12) },
        { kind: 'stygian', title: '幽境危战：假的一期', period: '2026-11-05 ~ 2026-11-20', schedule_id: 8, days_left: 12, error: '',
          record: scenario.empty ? '' : '单人 难度 5 · 128 秒', record_at: scenario.empty ? '' : ago(180), synced_at: scenario.empty ? '' : ago(180) },
      ],
    },
    birthdays: {
      error: '', warnings: [],
      rows: [
        { name: '胡桃', date: dayAt(0).slice(0, 10), days: 0, owned: true },
        { name: '莫娜', date: dayAt(3).slice(0, 10), days: 3, owned: true },
        { name: '迪奥娜', date: dayAt(6).slice(0, 10), days: 6, owned: false },
      ],
    },
    gacha: gacha(),
    notices: notices(),
    updating: [],
  }
}

const routes: MockRoute[] = [
  // mock 里公开数据都是现成的，没有后台更新
  route('GET', '/api/background', () => ({ updating: [] })),
  route('GET', '/api/today', ({ query }) => {
    if (!hasAccount()) fail(404, 'no_account', '还没有账号')
    if (query.all === 'true') {
      return ACCOUNTS.filter((a) => a.aid !== 'local').map((a) => {
        const b = briefing(a.uid, a.remark || a.nickname)
        if (!a.logged_in) b.note = { error: '登录已失效，需要重新登录', warnings: [], note: null, extras: null }
        return b
      })
    }
    const a = currentAccount()!
    const b = briefing(a.uid, a.remark || a.nickname)
    if (!a.logged_in && !scenario.noteError) b.note = { error: '没拿到实时便笺：这个账号还没登录米游社', warnings: [], note: null, extras: null }
    return b
  }, 150),
]

export default routes
