import { describe, expect, it } from 'vitest'
import {
  fmtAgo, fmtBenefit, fmtCountdown, fmtDate, fmtDateTime, fmtDaysLeft, fmtFullAt, fmtInt, fmtMora, fmtPct, fmtProb,
  fmtPulls, fmtRange, fmtRemain, fmtRemainUntil, fmtResin, fmtResinDays, fmtSigned, fmtWan, fmtWeekday, fmtWindow, parseIntLoose, recordLine,
} from '@/lib/format'

// 固定「现在」：2026-11-11 10:00 北京时间
const NOW = new Date('2026-11-11T10:00:00+08:00')

describe('整数与单位（§7.4）', () => {
  it('≥ 1,000 加千分位，< 1,000 不加', () => {
    expect(fmtInt(12000)).toBe('12,000')
    expect(fmtInt(999)).toBe('999')
    expect(fmtInt(1240)).toBe('1,240')
    expect(fmtInt(null)).toBe('—')
  })
  it('抽数、体力带单位并加空格', () => {
    expect(fmtPulls(78)).toBe('78 抽')
    expect(fmtResin(1240)).toBe('1,240 体力')
    expect(fmtResin(180)).toBe('180 体力')
    expect(fmtResinDays(1240, 180)).toBe('1,240 体力 · 约 7 天')
  })
  it('大额摩拉用「万」，保留 1 位并去掉 .0', () => {
    expect(fmtMora(1_250_000)).toBe('125 万摩拉')
    expect(fmtMora(2_092_530)).toBe('209.3 万摩拉')
    expect(fmtMora(80_000)).toBe('80,000 摩拉')
    expect(fmtWan(12_345_678)).toBe('1,234.6 万')
  })
  it('编辑时去掉千分位', () => {
    expect(parseIntLoose('12,000')).toBe(12000)
    expect(parseIntLoose('')).toBeNull()
    expect(parseIntLoose('abc')).toBeNull()
  })
})

describe('百分比', () => {
  it('概率：1 位小数，极端值写 < 0.1% / > 99.9%', () => {
    expect(fmtProb(0.743)).toBe('74.3%')
    expect(fmtProb(0.0004)).toBe('< 0.1%')
    expect(fmtProb(0.9996)).toBe('> 99.9%')
    expect(fmtProb(1)).toBe('100%')
    expect(fmtProb(0)).toBe('0%')
  })
  it('抗性带正负号的整数', () => {
    expect(fmtPct(-0.2, true)).toBe('-20%')
    expect(fmtPct(0.7, true)).toBe('+70%')
    expect(fmtPct(0.75)).toBe('75%')
  })
  it('预期收益 1 位小数带 +', () => {
    expect(fmtBenefit(12.4)).toBe('+12.4%')
  })
  it('带符号分数用真正的减号', () => {
    expect(fmtSigned(3)).toBe('+3')
    expect(fmtSigned(-3)).toBe('−3')
    expect(fmtSigned(4.3)).toBe('+4.3')
    expect(fmtSigned(0)).toBe('0')
  })
})

describe('日期与时间（按 Asia/Shanghai）', () => {
  it('今年不写年份，跨年写年份', () => {
    expect(fmtDate('2026-11-24T15:00:00+08:00', NOW)).toBe('11月24日')
    expect(fmtDate('2027-01-05T00:00:00+08:00', NOW)).toBe('2027年1月5日')
  })
  it('日期 + 时间 24 小时制', () => {
    expect(fmtDateTime('2026-11-24T15:00:00+08:00', NOW)).toBe('11月24日 15:00')
  })
  it('不跟随浏览器时区：UTC 时间按北京时间显示', () => {
    expect(fmtDateTime('2026-11-24T07:00:00Z', NOW)).toBe('11月24日 15:00')
  })
  it('区间用 ~ 连接', () => {
    expect(fmtRange('2026-11-04T06:00:00+08:00', '2026-11-24T14:59:00+08:00', NOW)).toBe('11月4日~11月24日')
  })
  it('星期', () => {
    expect(fmtWeekday(1)).toBe('周一')
    expect(fmtWeekday(7)).toBe('周日')
  })
  it('相对时间', () => {
    expect(fmtAgo(new Date(NOW.getTime() - 30_000), NOW)).toBe('刚刚')
    expect(fmtAgo(new Date(NOW.getTime() - 3 * 60_000), NOW)).toBe('3 分钟前')
    expect(fmtAgo(new Date(NOW.getTime() - 5 * 3600_000), NOW)).toBe('5 小时前')
    expect(fmtAgo('2026-11-01T10:00:00+08:00', NOW)).toBe('11月1日')
  })
  it('剩余时间', () => {
    expect(fmtRemain((4 * 60 + 32) * 60)).toBe('还剩 4 小时 32 分')
    expect(fmtRemain(13 * 86400 + 100)).toBe('还剩 13 天')
    expect(fmtRemain(25 * 60)).toBe('还剩 25 分')
    expect(fmtRemain(0)).toBe('已结束')
    expect(fmtRemainUntil('2026-11-11T14:32:00+08:00', NOW)).toBe('还剩 4 小时 32 分')
    expect(fmtDaysLeft(13)).toBe('还剩 13 天')
  })
  it('回满时刻：今天 / 明天 / 更远', () => {
    expect(fmtFullAt('2026-11-11T19:40:00+08:00', NOW)).toBe('19:40 回满')
    expect(fmtFullAt('2026-11-12T03:12:00+08:00', NOW)).toBe('明天 03:12 回满')
    expect(fmtFullAt('2026-11-26T03:12:00+08:00', NOW)).toBe('11月26日 03:12 回满')
  })
  it('倒计时', () => {
    expect(fmtCountdown(272)).toBe('4:32')
    expect(fmtCountdown(300)).toBe('5:00')
    expect(fmtCountdown(-3)).toBe('0:00')
  })
})

describe('今日简报的战绩摘要（只读本地缓存）', () => {
  it('有这一期战绩：摘要 + 几小时前同步', () => {
    const r = recordLine({ record: '最深 12-3 · ★36', record_at: '2026-11-11T07:00:00+08:00', synced_at: '2026-11-11T07:00:00+08:00' }, NOW)
    expect(r).toEqual({ text: '最深 12-3 · ★36', at: '战绩 3 小时前同步' })
  })
  it('同步过但没有这一期', () => {
    expect(recordLine({ record: '', record_at: '', synced_at: '2026-11-11T09:30:00+08:00' }, NOW)).toEqual({ text: '这一期还没有战绩', at: '上次同步 30 分钟前' })
  })
  it('从没同步过', () => {
    expect(recordLine({ record: '', record_at: '', synced_at: '' }, NOW)).toEqual({ text: '还没有同步战绩', at: '' })
  })
})

describe('维护时间段', () => {
  it('同一天只写一次日期，跨天两头都写', () => {
    expect(fmtWindow('2026-11-20T06:00:00+08:00', '2026-11-20T11:00:00+08:00', NOW)).toBe('11月20日 06:00–11:00')
    expect(fmtWindow('2026-12-31T23:00:00+08:00', '2027-01-01T01:00:00+08:00', NOW)).toBe('12月31日 23:00–2027年1月1日 01:00')
  })
})
