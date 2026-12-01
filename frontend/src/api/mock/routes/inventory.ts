/**
 * mock：背包（GOOD Inventory，每件带来源）、两步的进度、GOOD 导入、截图识别（上传 / 本机路径）、角色展柜（Enka）、扫描器。全部是虚构数据。
 * 场景：empty 什么都没有；backpackStep1 只同步了米游社；默认两步都做了；backpackStale 闲置部分很久没补。
 */
import type { Artifact, BackpackStatus, EnkaResult, Inventory, InventoryImportResult, OcrResult, ScannerInfo, Weapon } from '../../types'
import { ago, daysAgo, rng } from '../fixtures'
import { createJob, steps } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'

const SET_KEYS = ['CrimsonWitchOfFlames', 'EmblemOfSeveredFate', 'BlizzardStrayer', 'DeepwoodMemories', 'TenacityOfTheMillelith', 'NoblesseOblige', 'GoldenTroupe', 'HuskOfOpulentDreams', 'ShimenawasReminiscence']
const SLOTS = ['flower', 'plume', 'sands', 'goblet', 'circlet'] as const
const MAIN: Record<string, string[]> = {
  flower: ['hp'], plume: ['atk'], sands: ['hp_', 'atk_', 'def_', 'eleMas', 'enerRech_'],
  goblet: ['pyro_dmg_', 'hydro_dmg_', 'cryo_dmg_', 'electro_dmg_', 'hp_', 'atk_', 'eleMas'], circlet: ['critRate_', 'critDMG_', 'hp_', 'atk_', 'heal_'],
}
const SUBS = ['critRate_', 'critDMG_', 'atk_', 'hp_', 'def_', 'eleMas', 'enerRech_', 'atk', 'hp', 'def']
const SUB_STEP: Record<string, number> = { critRate_: 3.5, critDMG_: 7.0, atk_: 5.3, hp_: 5.3, def_: 6.6, eleMas: 21, enerRech_: 5.8, atk: 18, hp: 269, def: 21 }
/** 装备者是 GOOD 的角色 key；中文名由后端在 names 里给。 */
const OWNER_ZH: Record<string, string> = {
  HuTao: '胡桃', Yelan: '夜兰', Xingqiu: '行秋', Zhongli: '钟离', KamisatoAyaka: '神里绫华', Ganyu: '甘雨', Shenhe: '申鹤',
  KaedeharaKazuha: '枫原万叶', RaidenShogun: '雷电将军', Nahida: '纳西妲',
}
const OWNERS = Object.keys(OWNER_ZH)
const SETS: Record<string, string> = {
  CrimsonWitchOfFlames: '炽烈的炎之魔女', EmblemOfSeveredFate: '绝缘之旗印', BlizzardStrayer: '冰风迷途的勇士', DeepwoodMemories: '深林的记忆',
  TenacityOfTheMillelith: '千岩牢固', NoblesseOblige: '昔日宗室之仪', GoldenTroupe: '黄金剧团', HuskOfOpulentDreams: '华馆梦醒形骸记',
  ShimenawasReminiscence: '追忆之注连', GladiatorsFinale: '角斗士的终幕礼', ViridescentVenerer: '翠绿之影',
}
const WEAPON_ZH: Record<string, string> = {
  StaffOfHoma: '护摩之杖', AquaSimulacra: '若水', SacrificialSword: '祭礼剑', FavoniusSword: '西风剑', TheCatch: '「渔获」',
  MistsplitterReforged: '雾切之回光', AmosBow: '阿莫斯之弓', Deathmatch: '决斗之枪', EngulfingLightning: '薙草之稻光',
  AThousandFloatingDreams: '千夜浮梦', SplendorOfTranquilWaters: '静水流涌之辉', FavoniusWarbow: '西风猎弓', SacrificialBow: '祭礼弓',
  WolfsGravestone: '狼的末路', PrototypeArchaic: '试作古华', IronSting: '铁蜂刺',
}
const NAMES = { ...SETS, ...WEAPON_ZH, ...OWNER_ZH }

function artifacts(n: number): Artifact[] {
  const r = rng(11)
  const out: Artifact[] = []
  for (let i = 0; i < n; i++) {
    const slot = SLOTS[i % 5]
    const mains = MAIN[slot]
    const main = mains[Math.floor(r() * mains.length)]
    const subs: Artifact['substats'] = []
    const pool = SUBS.filter((s) => s !== main)
    while (subs.length < 4) {
      const k = pool[Math.floor(r() * pool.length)]
      if (!subs.some((s) => s.key === k)) subs.push({ key: k, value: +(SUB_STEP[k] * (1 + Math.floor(r() * 3))).toFixed(1) })
    }
    const level = [20, 20, 20, 16, 12, 8, 0][Math.floor(r() * 7)]
    out.push({
      setKey: SET_KEYS[Math.floor(r() * SET_KEYS.length)], slotKey: slot, level, rarity: r() > 0.15 ? 5 : 4, mainStatKey: main, substats: subs,
      location: i < 50 ? OWNERS[Math.floor(i / 5) % OWNERS.length] : '', lock: r() > 0.5,
    })
  }
  return out
}

function weapons(): Weapon[] {
  const keys = ['StaffOfHoma', 'AquaSimulacra', 'SacrificialSword', 'FavoniusSword', 'TheCatch', 'MistsplitterReforged', 'AmosBow', 'Deathmatch', 'EngulfingLightning', 'AThousandFloatingDreams', 'SplendorOfTranquilWaters', 'FavoniusWarbow', 'SacrificialBow', 'WolfsGravestone', 'PrototypeArchaic', 'IronSting']
  return keys.map((k, i) => ({ key: k, level: [90, 90, 90, 80, 90, 90, 70, 80, 90, 90, 1, 90, 50, 40, 1, 20][i], ascension: 6, refinement: 1 + (i % 5), location: i < 10 ? OWNERS[i] : '', lock: i < 12 }))
}

export const ART = artifacts(124)

/** 每件的来源：身上的来自米游社（每三件里有一件识别时也扫到了，合成一件），闲置的来自识别或导入。 */
const artSource = (a: Artifact, i: number) => (a.location ? (i % 3 === 0 && !scenario.backpackStep1 ? ['mihoyo', 'ocr'] : ['mihoyo']) : i % 4 === 0 ? ['import'] : ['ocr'])
const wepSource = (w: Weapon, i: number) => (w.location ? ['mihoyo'] : i % 2 ? ['import'] : ['ocr'])

/** 当前场景下的背包：只同步了米游社时只有身上的装备。 */
function backpack() {
  const arts = scenario.backpackStep1 ? ART.filter((a) => a.location) : ART
  const weps = scenario.backpackStep1 ? weapons().filter((w) => w.location) : weapons()
  return { arts, weps }
}

const UPLOAD = { image_mb: 20, video_mb: 2048, max_files: 500, image_exts: ['.png', '.jpg', '.jpeg', '.bmp', '.webp'], video_exts: ['.mp4', '.mov', '.mkv', '.avi', '.webm'] }

export function backpackStatus(): BackpackStatus {
  const none: BackpackStatus = {
    mihoyo: null, idle: null, idle_batches: [], enka: null, equipped_artifacts: 0, equipped_weapons: 0, idle_artifacts: 0, idle_weapons: 0,
    from_mihoyo: 0, from_step2: 0, overlap: 0, stale_days: 0, stale: false, stale_after: 30, upload: UPLOAD,
  }
  if (scenario.empty) return none
  const { arts, weps } = backpack()
  const srcs = [...arts.map(artSource), ...weps.map(wepSource)]
  const equippedA = arts.filter((a) => a.location).length
  const equippedW = weps.filter((w) => w.location).length
  const out: BackpackStatus = {
    ...none,
    mihoyo: { at: ago(180), characters: 10, artifacts: equippedA, weapons: equippedW },
    equipped_artifacts: equippedA, equipped_weapons: equippedW, idle_artifacts: arts.length - equippedA, idle_weapons: weps.length - equippedW,
    from_mihoyo: srcs.filter((s) => s.includes('mihoyo')).length,
  }
  if (scenario.backpackStep1) return out
  const step2 = srcs.filter((s) => s.includes('ocr') || s.includes('import'))
  const days = scenario.backpackStale ? 45 : 2
  return {
    ...out,
    idle: { at: daysAgo(days), characters: 0, artifacts: arts.filter((a, i) => artSource(a, i).some((x) => x !== 'mihoyo')).length, weapons: weps.length - equippedW },
    idle_batches: [
      { source: 'ocr', at: daysAgo(days + 1), artifacts: 60, weapons: 3 },
      { source: 'import', at: daysAgo(days), artifacts: 31, weapons: 3 },
    ],
    from_step2: step2.length, overlap: step2.filter((s) => s.includes('mihoyo')).length,
    stale_days: days, stale: days >= 30,
  }
}

/** 截图识别的结果：认出 n 件，其中两件没把握、等你确认。 */
function ocrResult(n: number): OcrResult {
  return {
    recognized: n, artifacts: Math.max(0, n - 2), weapons: 0, sets: SETS, names: NAMES, warnings: [],
    review: [
        { id: '1', image: 'IMG_0001.png', kind: 'artifact', confidence: 0.62, ocr: '炽烈的炎之魔女\n时之沙\n生命值 46.6%\n+20\n暴击率+10.5% 防御力+37 暴击伤害+7.8% 元素精通+40', item: { setKey: 'CrimsonWitchOfFlames', slotKey: 'sands', level: 20, rarity: 5, mainStatKey: 'hp_', substats: [{ key: 'critRate_', value: 10.5 }, { key: 'def', value: 37 }, { key: 'critDMG_', value: 7.8 }, { key: 'eleMas', value: 40 }], location: '', lock: false }, issues: ['副词条「元素精通」数值不在正常档位，可能识别错了一位'] },
        { id: '2', image: 'IMG_0002.png', kind: 'artifact', confidence: 0.55, ocr: '绝缘之旗印\n理之冠\n暴击伤害 62.2%\n+2O\n攻击力+5.8% 元素充能效率+11.0%', item: { setKey: 'EmblemOfSeveredFate', slotKey: 'circlet', level: 20, rarity: 5, mainStatKey: 'critDMG_', substats: [{ key: 'atk_', value: 5.8 }, { key: 'enerRech_', value: 11.0 }], location: '', lock: false }, issues: ['等级「+2O」里有字母 O，按 +20 处理', '副词条只认出 2 条'] },
    ],
  }
}

/** 合并后的背包（GET /api/inventory），每件带来源；什么都没有时 404 no_data。 */
export function inventoryView(): Inventory {
  if (scenario.empty) fail(404, 'no_data', '还没有背包数据', '导入 GOOD 文件，或者用截图识别')
  const { arts, weps } = backpack()
  return {
    format: 'GOOD', version: 2, source: 'teyvat-copilot', characters: [], artifacts: arts, weapons: weps,
    names: NAMES, sets: SETS,
    merged_at: ago(180), artifact_sources: arts.map(artSource), weapon_sources: weps.map(wepSource), warnings: [],
  }
}

export { ocrResult }

const routes: MockRoute[] = [
  route('GET', '/api/inventory', () => inventoryView()),
  route('GET', '/api/inventory/status', () => backpackStatus()),
  route('POST', '/api/inventory/ocr/upload', ({ form }) => {
    const files = (form?.getAll('files') ?? []) as File[]
    if (!files.length) fail(422, 'invalid_input', '没有收到文件')
    // 文件名带 phone / ipad 的当作手机、iPad 截图：和后端一样在上传时就拒绝，不进识别
    const bad = files.filter((f) => /phone|ipad/i.test(f.name))
    if (bad.length) fail(422, 'invalid_input', `目前只支持电脑 16:9 画面，手机/iPad 适配开发中：${bad.slice(0, 3).map((f) => `${f.name}（1170×2532）`).join('、')}不是 16:9`, '在电脑上截游戏全屏或窗口化 16:9 的画面再上传；手机上可以先导入 GOOD 文件')
    const big = files.find((f) => f.size > (/\.(mp4|mov|mkv|avi|webm)$/i.test(f.name) ? UPLOAD.video_mb : UPLOAD.image_mb) * 2 ** 20)
    if (big) fail(422, 'invalid_input', `${big.name} 超过上限`)
    const result = ocrResult(files.length)
    return {
      job_id: createJob([
        ...steps(['准备识别'], 500, ['加载 OCR 模型和元数据']),
        ...files.slice(0, 5).map((f, i) => ({ wait: 500, event: 'progress' as const, data: { step: '识别截图', index: 2, total: 3, message: `第 ${i + 1}/${files.length} 个：${f.name}，已认出 ${i * 3} 件` } })),
        { wait: 400, event: 'progress', data: { step: '保存结果', index: 3, total: 3, message: `认出 ${result.recognized} 件` } },
        { wait: 400, event: 'done', data: { result } },
      ]),
    }
  }, 400),
  route('POST', '/api/inventory/import', ({ form }): InventoryImportResult => {
    const f = form?.get('file') as File | null
    if (!f) fail(422, 'invalid_input', '没有收到文件')
    if (!/\.json$/i.test(f!.name)) fail(422, 'invalid_input', `「${f!.name}」不是 GOOD 格式的 JSON 文件：确认导出时选的是 GOOD（Genshin Open Object Description）`)
    return { characters: 48, weapons: 236, artifacts: 1204, warnings: ['12 件圣遗物的套装在元数据里找不到，已跳过', '角色以米游社数据为准，GOOD 里的角色等级没有覆盖'] }
  }, 600),
  route('POST', '/api/inventory/ocr', ({ body }) => {
    const path = String(body.path ?? '')
    if (!/^(\/|[A-Za-z]:\\)/.test(path)) fail(422, 'invalid_input', '路径必须是绝对路径（以 / 或盘符如 D:\\ 开头）')
    // 和后端一样：组件缺失在任务里才发现，error 事件带 hint（安装包版和源码版不同）
    if (/nodeps/.test(path)) return { job_id: createJob([...steps(['识别截图'], 400), { wait: 300, event: 'error', data: { code: 'unavailable', message: '没装 OCR 依赖', hint: '截图识别需要可选依赖：在项目目录运行 uv sync --extra ocr' } }]) }
    const n = /\.(png|jpe?g|webp|mp4)$/i.test(path) ? 1 : 200
    const result = ocrResult(n)
    return {
      job_id: createJob([
        ...steps(['识别截图'], 1400, [`${n} 张截图`]),
        { wait: 600, event: 'done', data: { result } },
      ]),
    }
  }),
  route('POST', '/api/inventory/ocr/confirm', ({ body }): InventoryImportResult => ({
    characters: 0, weapons: 0, artifacts: (body.ids ?? []).length, warnings: (body.discard ?? []).length ? [`丢弃了 ${(body.discard ?? []).length} 件`] : [],
  })),
  route('POST', '/api/inventory/enka/:uid', ({ params }) => {
    const uid = params.uid
    if (uid.endsWith('424')) return { job_id: createJob([...steps(['读取展柜'], 600), { wait: 400, event: 'error', data: { code: 'upstream_error', message: 'Enka 返回 424：这个 UID 的展柜正在维护，过几分钟再试。' } }]) }
    if (uid.endsWith('429')) return { job_id: createJob([...steps(['读取展柜'], 600), { wait: 400, event: 'error', data: { code: 'upstream_error', message: 'Enka 返回 429：请求太频繁，被限流了。等一分钟再试，工具不会自动重试。' } }]) }
    const cached = uid === '100000100'
    return {
      job_id: createJob([
        ...steps(['读取展柜'], 600),
        { wait: 400, event: 'done', data: { result: { uid, player: '旅行者 · 冒险等阶 60', fetched: !cached, characters: ['胡桃', '夜兰', '行秋', '钟离'], weapons: 4, artifacts: 20, warnings: [] } satisfies EnkaResult } },
      ]),
    }
  }),
  route('GET', '/api/inventory/scanners', (): ScannerInfo => ({ available: false, reason: '扫描器只能在 Windows 上运行（tc inventory scan）', scanners: {}, paths: {} })),
  route('POST', '/api/inventory/scanners/run', () => ({
    job_id: createJob([...steps(['运行扫描器', '导入 GOOD'], 900), { wait: 400, event: 'done', data: { result: { characters: 48, weapons: 236, artifacts: 1204, warnings: [] } } }]),
  })),
]

export default routes
