/**
 * mock 共用的假数据：账号、角色名单、时间工具。全部是虚构的，不含任何真实账号。
 * 时间都相对「现在」计算，这样树脂、剩余天数在任何时候打开都合理。
 */
import type { AccountView } from '../types'

export const NOW = () => new Date()

/** 北京时间 ISO 字符串（+08:00）。 */
export function iso(d: Date): string {
  const t = new Date(d.getTime() + 8 * 3600_000)
  return t.toISOString().replace('Z', '+08:00').replace(/\.\d{3}/, '')
}
export const ago = (minutes: number) => iso(new Date(Date.now() - minutes * 60_000))
export const later = (minutes: number) => iso(new Date(Date.now() + minutes * 60_000))
export const daysAgo = (d: number) => ago(d * 1440)
export const daysLater = (d: number) => later(d * 1440)

/** 某天 0 点偏移（北京时间），返回 ISO。 */
export function dayAt(offsetDays: number, hh = 0, mm = 0): string {
  const now = new Date(Date.now() + 8 * 3600_000)
  const base = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hh, mm) - 8 * 3600_000
  return iso(new Date(base + offsetDays * 86400_000))
}

export const DATA_VERSION = '7.2'

export const ACCOUNTS: AccountView[] = [
  {
    aid: '900004321', uid: '100000001', nickname: '旅行手账', remark: '小号', region_name: '天空岛', level: 60,
    current: true, synced_at: ago(180), gacha_at: ago(170), note_at: ago(3), logged_in: true,
    challenge_hint: '上次人机验证 25 分钟前，按以往记录约 20 分钟失效',
  },
  {
    aid: '900004321', uid: '500000001', nickname: '星落湖钓鱼人', remark: 'B服号', region_name: '世界树', level: 58,
    current: false, synced_at: daysAgo(3), gacha_at: daysAgo(10), note_at: null, logged_in: true, challenge_hint: '',
  },
  {
    aid: '900008765', uid: '100000222', nickname: '晨曦酒庄', remark: '', region_name: '天空岛', level: 45,
    current: false, synced_at: daysAgo(40), gacha_at: '', note_at: null, logged_in: false, challenge_hint: '',
  },
  {
    aid: 'local', uid: '100000100', nickname: '朋友的号', remark: '友', region_name: '天空岛', level: 57,
    current: false, synced_at: daysAgo(1), gacha_at: '', note_at: null, logged_in: false, challenge_hint: '',
  },
]

/** 角色名单（名字、元素、武器类型、星级）。名字是游戏内中文名，只作为文字使用。 */
export const ROSTER: { name: string; element: string; weapon_type: string; rarity: number }[] = [
  { name: '胡桃', element: '火', weapon_type: '长柄武器', rarity: 5 },
  { name: '夜兰', element: '水', weapon_type: '弓', rarity: 5 },
  { name: '行秋', element: '水', weapon_type: '单手剑', rarity: 4 },
  { name: '钟离', element: '岩', weapon_type: '长柄武器', rarity: 5 },
  { name: '神里绫华', element: '冰', weapon_type: '单手剑', rarity: 5 },
  { name: '甘雨', element: '冰', weapon_type: '弓', rarity: 5 },
  { name: '申鹤', element: '冰', weapon_type: '长柄武器', rarity: 5 },
  { name: '枫原万叶', element: '风', weapon_type: '单手剑', rarity: 5 },
  { name: '雷电将军', element: '雷', weapon_type: '长柄武器', rarity: 5 },
  { name: '纳西妲', element: '草', weapon_type: '法器', rarity: 5 },
  { name: '芙宁娜', element: '水', weapon_type: '单手剑', rarity: 5 },
  { name: '班尼特', element: '火', weapon_type: '单手剑', rarity: 4 },
  { name: '香菱', element: '火', weapon_type: '长柄武器', rarity: 4 },
  { name: '菲谢尔', element: '雷', weapon_type: '弓', rarity: 4 },
  { name: '久岐忍', element: '雷', weapon_type: '单手剑', rarity: 4 },
  { name: '砂糖', element: '风', weapon_type: '法器', rarity: 4 },
  { name: '旅行者（岩）', element: '岩', weapon_type: '单手剑', rarity: 5 },
  { name: '米提亚', element: '火', weapon_type: '法器', rarity: 5 },
  { name: '莫娜', element: '水', weapon_type: '法器', rarity: 5 },
  { name: '迪奥娜', element: '冰', weapon_type: '弓', rarity: 4 },
]

export function rosterOf(name: string) {
  return ROSTER.find((r) => r.name === name)
}

/** 简单的确定性伪随机（让 mock 数据每次一样）。 */
export function rng(seed: number) {
  let s = seed >>> 0
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0
    return s / 2 ** 32
  }
}

/** 一个 21×21 的假二维码 SVG（不是可扫描的码，只用于 mock 演示布局）。二维码本身固定黑色模块（页面用 <img> 显示，外层白底）。 */
export function fakeQrSvg(seed: number): string {
  const r = rng(seed)
  const n = 25
  let cells = ''
  for (let y = 0; y < n; y++)
    for (let x = 0; x < n; x++) {
      const finder = (x < 7 && y < 7) || (x >= n - 7 && y < 7) || (x < 7 && y >= n - 7)
      if (finder) {
        const fx = x >= n - 7 ? x - (n - 7) : x
        const fy = y >= n - 7 ? y - (n - 7) : y
        const ring = fx === 0 || fx === 6 || fy === 0 || fy === 6 || (fx >= 2 && fx <= 4 && fy >= 2 && fy <= 4)
        if (ring) cells += `<rect x="${x}" y="${y}" width="1" height="1"/>`
      } else if (r() > 0.55) cells += `<rect x="${x}" y="${y}" width="1" height="1"/>`
    }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 ${n + 4} ${n + 4}" shape-rendering="crispEdges"><g fill="black">${cells}</g></svg>`
}
