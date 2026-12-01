/**
 * 数字与时间格式（DESIGN_SYSTEM_PROMPT §7.4）。所有页面都调用这里，不在组件里手写格式。
 * 时区一律按 Asia/Shanghai 显示（国服按北京时间刷新），不跟随浏览器时区。
 */

const TZ = 'Asia/Shanghai'
const intFmt = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 })

type DateLike = string | number | Date

function toDate(d: DateLike): Date {
  return d instanceof Date ? d : new Date(d)
}

/** 整数：≥ 1,000 加千分位。 */
export function fmtInt(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  const r = Math.round(n)
  return Math.abs(r) < 1000 ? String(r) : intFmt.format(r)
}

/** 带单位的数量：「12,000 原石」「78 抽」「1,240 体力」。 */
export function fmtCount(n: number | null | undefined, unit: string): string {
  return `${fmtInt(n)} ${unit}`
}

/** 抽数。 */
export const fmtPulls = (n: number | null | undefined) => fmtCount(n, '抽')
/** 体力（树脂消耗的计算结果）。 */
export const fmtResin = (n: number | null | undefined) => fmtCount(n, '体力')

/** 大额：≥ 100,000 用「万」，保留 1 位小数并去掉末尾 .0。返回不带单位的数字串。 */
export function fmtWan(n: number): string {
  if (Math.abs(n) < 100_000) return fmtInt(n)
  const w = Math.round(n / 1000) / 10
  const [int, frac] = w.toFixed(1).split('.')
  const head = fmtInt(Number(int))
  return frac === '0' ? `${head} 万` : `${head}.${frac} 万`
}

function trimZero(s: string): string {
  return s.replace(/\.0$/, '')
}

/** 摩拉：「125 万摩拉」「80,000 摩拉」。 */
export function fmtMora(n: number): string {
  return Math.abs(n) < 100_000 ? `${fmtInt(n)} 摩拉` : `${fmtWan(n)}摩拉`
}

/** 概率（0~1）：0.1%–99.9% 保留 1 位小数；更小写「< 0.1%」，更大写「> 99.9%」；只有确定为 1 时写 100%。 */
export function fmtProb(p: number | null | undefined): string {
  if (p == null || Number.isNaN(p)) return '—'
  if (p <= 0) return '0%'
  if (p >= 1) return '100%'
  const pct = p * 100
  if (pct < 0.1) return '< 0.1%'
  if (pct > 99.9) return '> 99.9%'
  return `${pct.toFixed(1)}%`
}

/** 抗性、加成、出场率：整数百分比；signed=true 时带正负号（抗性）。输入是小数（0.1 = 10%）。 */
export function fmtPct(v: number, signed = false): string {
  const r = Math.round(v * 100)
  const s = r < 0 ? `-${Math.abs(r)}` : signed && r > 0 ? `+${r}` : String(r)
  return `${s}%`
}

/** 预期收益（UpgradeItem.benefit 已经是百分数）：1 位小数，带 +。 */
export function fmtBenefit(v: number): string {
  const s = v.toFixed(1)
  return v >= 0 ? `+${s}%` : `${s}%`
}

/** 带符号的分数（元素适配分）：+3、-3、+4.3。用真正的减号 U+2212 便于阅读。 */
export function fmtSigned(v: number, digits = 1): string {
  const r = Number(v.toFixed(digits))
  const body = trimZero(Math.abs(r).toFixed(digits))
  if (r > 0) return `+${body}`
  if (r < 0) return `−${body}`
  return '0'
}

/** 体力 + 天数：「1,240 体力 · 约 7 天」。天数向上取整。 */
export function fmtResinDays(resin: number, daily: number): string {
  const days = daily > 0 ? Math.ceil(resin / daily) : 0
  return `${fmtResin(resin)} · 约 ${days} 天`
}

interface Parts { y: number; m: number; d: number; hh: string; mm: string; wd: number }
const partFmt = new Intl.DateTimeFormat('en-US', {
  timeZone: TZ, year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', weekday: 'short',
})
const WD: Record<string, number> = { Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6, Sun: 7 }

function parts(d: DateLike): Parts {
  const o: Record<string, string> = {}
  for (const p of partFmt.formatToParts(toDate(d))) o[p.type] = p.value
  return { y: +o.year, m: +o.month, d: +o.day, hh: o.hour, mm: o.minute, wd: WD[o.weekday] ?? 1 }
}

/** 日期：今年「11月24日」，不是今年「2027年1月5日」。 */
export function fmtDate(d: DateLike, now: DateLike = new Date()): string {
  const p = parts(d)
  const n = parts(now)
  return p.y === n.y ? `${p.m}月${p.d}日` : `${p.y}年${p.m}月${p.d}日`
}

/** 日期 + 时间：「11月24日 15:00」。 */
export function fmtDateTime(d: DateLike, now: DateLike = new Date()): string {
  const p = parts(d)
  return `${fmtDate(d, now)} ${p.hh}:${p.mm}`
}

/** 时刻：「15:00」。 */
export function fmtTime(d: DateLike): string {
  const p = parts(d)
  return `${p.hh}:${p.mm}`
}

/** 星期：1~7 → 周一…周日（游戏日由后端给，前端不自己算）。 */
export function fmtWeekday(w: number): string {
  return '周' + ['一', '二', '三', '四', '五', '六', '日'][(w - 1 + 7) % 7]
}

/** 区间：「11月4日~11月24日」。 */
export function fmtRange(a: DateLike, b: DateLike, now: DateLike = new Date()): string {
  return `${fmtDate(a, now)}~${fmtDate(b, now)}`
}

/** 时间段：同一天「11月20日 06:00–11:00」；跨天「11月20日 23:00–11月21日 01:00」。 */
export function fmtWindow(a: DateLike, b: DateLike, now: DateLike = new Date()): string {
  const pa = parts(a)
  const pb = parts(b)
  const same = pa.y === pb.y && pa.m === pb.m && pa.d === pb.d
  return `${fmtDateTime(a, now)}–${same ? `${pb.hh}:${pb.mm}` : fmtDateTime(b, now)}`
}

/** 相对时间（过去）：刚刚 / x 分钟前 / x 小时前 / 日期。 */
export function fmtAgo(d: DateLike, now: DateLike = new Date()): string {
  const diff = (toDate(now).getTime() - toDate(d).getTime()) / 60000
  if (diff < 1) return '刚刚'
  if (diff < 60) return `${Math.floor(diff)} 分钟前`
  if (diff < 60 * 24) return `${Math.floor(diff / 60)} 小时前`
  return fmtDate(d, now)
}

/**
 * 今日简报挑战卡片里本人战绩那一行（只读本地缓存，后端在 ChallengeRow 上给 record / record_at / synced_at）：
 * 有这一期 →「最深 12-3 · ★36」+「战绩 3 小时前同步」；同步过但没有这一期 →「这一期还没有战绩」；从没同步 →「还没有同步战绩」。
 */
export function recordLine(c: { record: string; record_at: string; synced_at: string }, now: DateLike = new Date()): { text: string; at: string } {
  if (c.record) return { text: c.record, at: c.record_at ? `战绩 ${fmtAgo(c.record_at, now)}同步` : '' }
  if (c.synced_at) return { text: '这一期还没有战绩', at: `上次同步 ${fmtAgo(c.synced_at, now)}` }
  return { text: '还没有同步战绩', at: '' }
}

/** 剩余时长（秒）：≥ 1 天「还剩 x 天」；< 1 天「还剩 x 小时 y 分」；< 1 小时「还剩 y 分」。 */
export function fmtRemain(seconds: number): string {
  if (seconds <= 0) return '已结束'
  const mins = Math.ceil(seconds / 60)
  if (mins >= 60 * 24) return `还剩 ${Math.floor(mins / (60 * 24))} 天`
  if (mins >= 60) {
    const h = Math.floor(mins / 60)
    const m = mins % 60
    return m ? `还剩 ${h} 小时 ${m} 分` : `还剩 ${h} 小时`
  }
  return `还剩 ${mins} 分`
}

/** 活动剩余时间，精确到小时：「还剩 2 天 5 小时」「还剩 3 小时 10 分」「还剩 8 分」；过了是「已结束」。 */
export function fmtRemainDH(d: DateLike, now: DateLike = new Date()): string {
  const seconds = (toDate(d).getTime() - toDate(now).getTime()) / 1000
  if (seconds < 86400) return fmtRemain(seconds)
  const hours = Math.floor(seconds / 3600)
  const h = hours % 24
  return `还剩 ${Math.floor(hours / 24)} 天${h ? ` ${h} 小时` : ''}`
}

/** 剩余时长（到某个时刻）。 */
export function fmtRemainUntil(d: DateLike, now: DateLike = new Date()): string {
  return fmtRemain((toDate(d).getTime() - toDate(now).getTime()) / 1000)
}

/** 剩余天数（后端给整数天）：「还剩 13 天」/「今天结束」。 */
export function fmtDaysLeft(days: number): string {
  return days <= 0 ? '今天结束' : `还剩 ${days} 天`
}

/** 回满时刻：今天「19:40 回满」；明天「明天 03:12 回满」；更远「11月26日 03:12 回满」。 */
export function fmtFullAt(d: DateLike, now: DateLike = new Date()): string {
  const p = parts(d)
  const n = parts(now)
  const dayMs = 86400000
  const dayIndex = (x: Parts) => Date.UTC(x.y, x.m - 1, x.d) / dayMs
  const delta = dayIndex(p) - dayIndex(n)
  const t = `${p.hh}:${p.mm}`
  if (delta <= 0) return `${t} 回满`
  if (delta === 1) return `明天 ${t} 回满`
  return `${fmtDate(d, now)} ${t} 回满`
}

/** 倒计时：「4:32」。 */
export function fmtCountdown(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** UID：不加千分位。 */
export function fmtUid(uid: string): string {
  return uid
}

/** UID 后 4 位：「·0001」。 */
export function uidTail(uid: string): string {
  return uid.slice(-4)
}

/** 编辑时去掉千分位，失焦时格式化。 */
export function parseIntLoose(s: string): number | null {
  const t = s.replace(/[,，\s]/g, '')
  if (t === '') return null
  const n = Number(t)
  return Number.isFinite(n) ? Math.trunc(n) : null
}

/** 用秒表示的时长：「1.8 秒」。 */
export function fmtSeconds(s: number): string {
  return `${trimZero(s.toFixed(1))} 秒`
}
