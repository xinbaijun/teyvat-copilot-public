/**
 * mock：头像名单。真实后端的名单是元数据里的全部角色（拥有和没拥有的都有）+ 战绩、观测枢里的新角色，图片第一次显示时下载到本机；
 * mock 列出演示数据里出现的角色。图片本身由 lib/avatars.ts 的 mockPortrait 在本地生成 SVG，mock 不带游戏美术。
 */
import type { AvatarIndex } from '@/lib/avatars'
import { ROSTER } from '../fixtures'
import { route, type MockRoute } from '../router'

// 演示数据里出现、但没拥有的角色（体系规划、抽卡规划、记录）：真实环境里它们也有头像
const UNOWNED = ['七七', '伊涅芙', '刻晴', '北斗', '奥黛塔', '希诺宁', '提纳里', '桑多涅', '爱诺', '珊瑚宫心海', '珐露珊',
  '琴', '瓦列里', '茜特菈莉', '菈乌玛', '菲林斯', '诺艾尔', '迪卢克', '迪希雅', '那维莱特', '阿罗夏', '阿蕾奇诺', '魈']
// 留一个没有头像的角色，演示文字占位（离线下载不到、图片加载失败时就是这样）
const WITHOUT = new Set(['班尼特'])

export function avatarIndex(): AvatarIndex {
  const names = [...ROSTER.map((c) => c.name.replace(/（.*）$/, '')), ...UNOWNED].filter((n) => !WITHOUT.has(n))
  return { names: [...new Set(names)].sort(), source: '米游社战绩（个人主页）、米游社观测枢、Enka.Network，运行时下载并只缓存在本机；图片版权归米哈游' }
}

const routes: MockRoute[] = [route('GET', '/api/assets/avatars', () => avatarIndex(), 40)]
export default routes
