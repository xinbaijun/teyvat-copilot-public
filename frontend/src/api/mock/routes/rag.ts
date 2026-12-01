/** mock：攻略问答（rag/corpus.py 的 Chunk + rag/search.py 的 Hit）、账号练度摘要。正文和练度都是虚构的示例。 */
import type { AccountContext, AccountContextSection, AccountText, AskResult, HitView, IndexResult, SearchResponse } from '../../types'

type Chunk = Omit<HitView, 'score' | 'weight' | 'note' | 'cite'>
import { createJob, steps } from '../jobs'
import { fail, route, type MockRoute } from '../router'
import { scenario } from '../state'
import { config, hasAccount } from './core'

const BW = { author: '原神 BWIKI 贡献者', source: '原神 BWIKI', license: 'CC BY-NC-SA 4.0', fetched: '2026-11-09', kind: 'guide', doc: '' }

const CHUNKS: (Chunk & { note?: string; base: number })[] = [
  {
    ...BW, id: 'bw-hutao-team', title: '胡桃/攻略·阵容搭配·胡夜万班配队分析', version: '7.1', url: 'https://wiki.biligame.com/ys/胡桃/攻略',
    text: '胡夜万班是胡桃最常用的配队之一。夜兰提供稳定的后台水元素附着和随时间提升的增伤，万叶负责聚怪和减抗，班尼特提供攻击力加成和治疗。\n二命以前的夜兰需要注意协同攻击的时机，开大后尽快切回胡桃。',
    characters: ['胡桃', '夜兰', '枫原万叶', '班尼特'], scene: ['深渊'], base: 0.82,
  },
  {
    ...BW, id: 'bw-hutao-xq', title: '胡桃/攻略·阵容搭配·胡行钟', version: '6.9', url: 'https://wiki.biligame.com/ys/胡桃/攻略#胡行钟',
    text: '胡行钟是老牌的蒸发队。行秋的雨帘剑提供抗打断和减伤，钟离的护盾让胡桃可以安心站场，第四个位置可以放莫娜或夜兰。',
    characters: ['胡桃', '行秋', '钟离'], scene: ['深渊'], base: 0.71, note: '可能过时：落后当前 7.2 共 3 个版本',
  },
  {
    id: 'game-hutao-skill', title: '胡桃 · 元素战技「蝶引来生」', text: '消耗一部分生命值，胡桃进入彼岸蝶舞状态：攻击力提高，提高值基于进入状态时胡桃的生命值上限；普通攻击与重击转为火元素伤害。',
    kind: 'game', source: '游戏数据（Snap.Metadata）', url: '', author: '', version: '7.2', license: 'MIT', fetched: '', doc: '', characters: ['胡桃'], scene: [], base: 0.64,
  },
  {
    id: 'guide-my-notes', title: '我的深渊笔记：12 层上半', text: '这期 12-1 上半怪物冰抗高，胡桃队打得比较顺。记得先用钟离开盾再进场，夜兰大招别和胡桃 E 错开太久。',
    kind: 'guide', source: '我的攻略', url: '', author: '', version: '7.2', license: '', fetched: '', characters: ['胡桃'], scene: ['深渊'], doc: '/Users/you/teyvat-copilot/data/rag/guides/abyss-notes.md', base: 0.58,
  },
  {
    ...BW, id: 'bw-yelan', title: '夜兰/攻略·输出手法', version: '7.0', url: 'https://wiki.biligame.com/ys/夜兰/攻略',
    text: '夜兰的元素爆发会在前台角色普通攻击时发动协同攻击，适合和高频普攻的主 C 一起使用。元素战技可以按住拉长距离，用来聚集敌人。',
    characters: ['夜兰'], scene: ['深渊'], base: 0.55,
  },
]

function hits(q: string, character?: string, scene?: string, k = 5): HitView[] {
  if (scenario.empty) return []
  if (/没有|不存在|xyz/i.test(q)) return []
  return CHUNKS.filter((c) => (!character || c.characters.includes(character)) && (!scene || !c.scene.length || c.scene.includes(scene)))
    .slice(0, k)
    .map((c, i) => {
      const { note, base, ...chunk } = c
      const cite = [chunk.title, chunk.author && ` — ${chunk.author}`, chunk.source && `，${chunk.source}`].filter(Boolean).join('')
      return { ...chunk, score: base * 10 - i * 0.3, weight: note ? 0.8 : 1, note: note ?? '', cite }
    })
}

// ---- 账号练度摘要（service/account_context.py 的输出格式） ----
const ROSTER: Record<string, { brief: string; detail: string[] }> = {
  胡桃: {
    brief: '胡桃 Lv90 C1 天赋10/9/9 护摩之杖 R1 追忆之注连4 评分86',
    detail: ['胡桃（火·长柄武器·5星）', '等级 90（突破 6）· 命座 1 · 天赋 10/9/9 · 好感 10', '武器 护摩之杖 Lv90 精炼 1',
      '圣遗物 追忆之注连4；主词条 沙 生命值% / 杯 火元素伤害加成 / 头 暴击率；双暴词条值 196',
      '副词条合计 暴击伤害 62.2%，暴击率 31.1%，生命值% 24.5%，元素精通 42',
      '面板 生命 34120 攻击 1203 防御 876 精通 142 暴击 68.4% 爆伤 214.6% 充能 111.0% 火元素伤 61.6%',
      '养成评分 86 分（优秀），按「输出」；还差：元素爆发 9 → 10'],
  },
  夜兰: {
    brief: '夜兰 Lv90 C0 天赋6/9/10 若水 R1 绝缘之旗印4 评分81',
    detail: ['夜兰（水·弓·5星）', '等级 90（突破 6）· 命座 0 · 天赋 6/9/10 · 好感 8', '武器 若水 Lv90 精炼 1',
      '圣遗物 绝缘之旗印4；主词条 沙 生命值% / 杯 水元素伤害加成 / 头 暴击伤害；双暴词条值 205',
      '副词条合计 暴击率 38.9%，元素充能效率 32.4%，生命值% 15.2%', '面板 生命 31890 攻击 941 防御 548 暴击 72.1% 爆伤 236.0% 充能 168.5%',
      '养成评分 81 分（优秀），按「输出」'],
  },
  枫原万叶: { brief: '枫原万叶 Lv90 C0 天赋1/9/9 苍古自由之誓 R1 翠绿之影4 评分79', detail: [] },
  班尼特: { brief: '班尼特 Lv80 C5 天赋1/9/12 西风剑 R3 昔日宗室之仪4 评分74', detail: [] },
  行秋: { brief: '行秋 Lv80 C6 天赋1/12/12 祭礼剑 R5 绝缘之旗印4 评分72', detail: [] },
  钟离: { brief: '钟离 Lv90 C0 天赋1/9/9 西风长枪 R2 千岩牢固4 评分70', detail: [] },
}

function accountContext(question: string, character?: string): AccountContext {
  const confirmed = config.find((c) => c.key === 'ask.account')?.source !== 'default'
  const on = !/^(off|0|false)$/i.test(config.find((c) => c.key === 'ask.account')?.value ?? '')
  const base: AccountContext = { enabled: on, confirmed, attached: false, note: '', focus: [], sections: [], text: '', chars: 0, tokens: 0, budget: 3000, trimmed: false }
  if (!on) return { ...base, note: '已关闭「问答附带账号练度」' }
  if (!hasAccount()) return { ...base, note: '没有登录或导入账号' }
  const focus = Object.keys(ROSTER).filter((n) => question.includes(n) || n === character).slice(0, 4)
  const sec = (key: string, title: string, lines: string[], priority = 9): AccountContextSection => ({ key, title, lines, omitted: 0, priority, keep: 1 })
  const sections = [
    sec('account', '账号概况', ['冒险等阶 58，世界等级 8', '角色 6 个，最近同步 2026-11-11 21:30', '以下是提问者本人账号的本地数据，可能不是最新']),
    ...(focus.length ? [sec('focus', '角色详细', focus.map((n) => ROSTER[n].detail.join('\n')))] : []),
    sec('roster', focus.length ? '其余角色概要' : '角色概要', Object.keys(ROSTER).filter((n) => !focus.includes(n)).map((n) => ROSTER[n].brief), 1),
    sec('records', '本期战绩', [/深渊/.test(question)
      ? '深境螺旋 第 125 期（同步于 2026-11-11 21:30）：最深 12-3 · 深境 ★33/36\n12-3 ★2/3：上半 胡桃/夜兰/枫原万叶/班尼特 | 下半 雷电将军/行秋/香菱/钟离'
      : '深境螺旋 第 125 期（同步于 2026-11-11 21:30）：最深 12-3 · 深境 ★33/36',
    '幻想真境剧诗 第 18 期：第 8 幕 · ★6 · 困难'], 4),
    sec('materials', '关键材料', ['摩拉 3,120,400；大英雄的经验 186；精锻用魔矿 241；智识之冕 1'], 5),
    sec('plan', '养成计划', ['当前计划「深渊」：胡桃 Lv80→90 天赋 10/9/9→10/9/10；夜兰 Lv90 天赋 6/9/10→6/9/10'], 3),
  ]
  const text = sections.map((s) => [`【${s.title}】`, ...s.lines.flatMap((l) => l.split('\n').map((x, i) => (i ? `  ${x}` : x)))].join('\n')).join('\n\n')
  return { ...base, attached: true, focus, sections, text, chars: text.length, tokens: Math.round(text.length * 0.7) }
}

function exportText(format: string, brief: boolean): AccountText {
  const names = Object.keys(ROSTER)
  const lines = names.flatMap((n) => (brief || !ROSTER[n].detail.length
    ? [format === 'md' ? `- ${ROSTER[n].brief}` : ROSTER[n].brief]
    : ROSTER[n].detail.map((x, i) => (format === 'md' ? (i ? `  - ${x}` : `- ${x}`) : (i ? `  ${x}` : x)))))
  const title = '原神账号练度（2026-11-12 导出，不含 UID）'
  const text = format === 'md' ? `# ${title}\n\n## 角色\n${lines.join('\n')}\n` : `${title}\n\n【角色】\n${lines.join('\n')}\n`
  return { format, text, chars: text.length, characters: names.length }
}

const INDEX = { chunks: 6059, game: 5800, wiki_at: '2026-11-09', guides: 3 }
const LICENSES = ['原神 BWIKI 的内容由原神 BWIKI 贡献者编写，按 CC BY-NC-SA 4.0 许可使用：署名、非商业、相同方式共享。', '游戏数据来自 Snap.Metadata（MIT），文本版权归米哈游所有。']

const routes: MockRoute[] = [
  route('GET', '/api/rag/search', ({ query }): SearchResponse => {
    // k=0 只要索引概况（和后端一致）
    if (query.k === '0') return { hits: [], notes: [], licenses: [], index: scenario.empty ? { chunks: 0, game: 0, wiki_at: '', guides: 0 } : INDEX }
    if (scenario.empty) fail(404, 'no_data', '索引是空的：先运行 tc rag build，或 tc guides add 导入攻略')
    return {
      hits: hits(query.q ?? '', query.character, query.scene, Number(query.k ?? 5)),
      notes: query.min_version ? [`只保留 ${query.min_version} 及以后版本的资料`] : [], licenses: LICENSES, index: null,
    }
  }, 120),
  route('GET', '/api/ask/context', ({ query }): AccountContext => accountContext(query.question ?? '', query.character), 80),
  route('GET', '/api/ask/export', ({ query }): AccountText => {
    if (!hasAccount()) fail(404, 'no_account', '还没有账号：先登录米游社或导入背包')
    return exportText(query.format ?? 'md', query.brief === 'true')
  }, 120),
  route('POST', '/api/ask', ({ body }) => {
    const h = hits(String(body.question ?? ''), body.characters?.[0], body.scene)
    const account = accountContext(String(body.question ?? ''), body.characters?.[0])
    // 和后端一样：没配模型时不报错，llm=false 只给检索结果
    if (scenario.noLlm) {
      const result: AskResult = { answer: '', used: [], hits: h, licenses: LICENSES, notes: [], llm: false, model: '', empty_index: false, account }
      return { job_id: createJob([...steps(['检索并回答'], 400), { wait: 300, event: 'done', data: { result } }]) }
    }
    const noCite = /随便/.test(String(body.question ?? ''))
    const result: AskResult = {
      answer: noCite
        ? '胡桃一般搭配水元素角色打蒸发，再带一个护盾或治疗角色保证站场。'
        : '胡桃最常用的是胡夜万班：夜兰提供后台水元素附着和增伤，万叶聚怪减抗，班尼特加攻击力和治疗[1]。\n二命以前的夜兰要注意协同攻击的时机[1]。如果手上没有夜兰，可以用行秋 + 钟离的老配置，钟离的护盾让胡桃能安心站场[2]。\n胡桃进入彼岸蝶舞状态后，攻击力加成基于生命值上限，所以圣遗物优先堆生命值[3]。',
      used: noCite ? [] : [1, 2, 3], hits: h, licenses: LICENSES, notes: [], llm: true, model: 'openai example-chat', empty_index: false, account,
    }
    return {
      job_id: createJob([
        { wait: 400, event: 'progress', data: { step: '检索并回答', index: 1, total: 1, message: '' } },
        { wait: 2000, event: 'done', data: { result } },
      ]),
    }
  }, 100),
  route('POST', '/api/rag/build', ({ body }) => ({
    job_id: createJob([
      ...(body.what === 'wiki'
        ? steps(['BWIKI'], 2000, ['wiki.biligame.com，遵守 robots.txt'])
        : steps(['游戏数据索引'], 1400, ['角色、武器、圣遗物、怪物'])),
      { wait: 500, event: 'done', data: { result: { stats: INDEX, added: body.what === 'wiki' ? 320 : 5800, notes: [] } satisfies IndexResult } },
    ]),
  })),
  route('POST', '/api/rag/guides', () => ({
    job_id: createJob([...steps(['导入攻略'], 500), { wait: 300, event: 'done', data: { result: { stats: { ...INDEX, guides: INDEX.guides + 1 }, added: 4, notes: [] } satisfies IndexResult } }]),
  })),
]

export default routes
