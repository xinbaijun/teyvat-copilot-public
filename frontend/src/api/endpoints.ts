/**
 * 类型化的 API 客户端：一条路由一个函数，路由表见 docs/design/TECH_STACK.md §4.2，字段以 openapi.json 为准。
 * 「任务」类接口返回 { job_id }，用 useJobs().run({ start: () => xxx() }) 启动并订阅 SSE；
 * done 事件的 result 类型写在各函数的注释里（types.ts 里同名）。
 */
import { api, del, get, patch, post, put } from './client'
import type {
  AccountContext, AccountsResult, AccountText, AccountView, AdviseRequest, AlertEvent, AlertSettings, AlertStatus, BackgroundView, Advice, BannerHistoryResponse, BannersResponse, Briefing, CharacterDetail,
  CharactersResponse, CommunityStats, ConfigItem, Cultivation, Dual, Entry, EntryChange, GachaAdviseRequest,
  GachaImportResult, GachaPlanRequest, ImportDataResult, GachaPlanResult, GachaRecord, GachaResult, GachaStats, HaveImport, Inventory,
  InventoryImportResult, BackpackStatus, JobRef, NoteView, PlanResult, RecordView, ScannerInfo, SceneResponse, SearchResponse,
  SessionView, SystemPlanResult, SystemsCatalog, SystemsPlanRequest, PullAdviceRequest, PullAdviceResult, SystemDrafts, DraftView, DraftsProposeRequest, PromoteRequest, PromoteResult, TeamPlan, ArtifactAllRatings, ArtifactRatings, RatingCriteria, UpgradeAdvice, UpgradeRequest, WorldLevel,
} from './types'

const enc = encodeURIComponent

export const Api = {
  // 会话与账号
  session: () => get<SessionView>('/api/session'),
  auth: (token: string) => post<SessionView>('/api/auth', { token }),
  accounts: () => get<AccountView[]>('/api/accounts'),
  setCurrent: (account: string) => post<AccountView>('/api/accounts/current', { account }),
  renameAccount: (uid: string, remark: string) => patch<AccountView>(`/api/accounts/${enc(uid)}`, { remark }),
  deleteAccount: (uid: string, whole = false) => del<void>(`/api/accounts/${enc(uid)}`, { whole }),
  /** 任务，result 是 DoctorResult。 */
  doctor: () => post<JobRef>('/api/doctor'),

  // 登录（任务）
  /** result 是 AccountsResult。 */
  loginQr: () => post<JobRef>('/api/login/qr'),
  /** 二维码过期后刷新（同一个任务继续推送新的 qr 事件）。 */
  loginQrRefresh: (jobId: string) => post<void>(`/api/login/qr/${enc(jobId)}/refresh`),
  /** result 是 MobileSent（login_id），verify 时一起提交。 */
  loginMobileSend: (mobile: string) => post<JobRef>('/api/login/mobile/send', { mobile }),
  /** result 是 AccountsResult。 */
  loginMobileVerify: (captcha: string, login_id: string) => post<JobRef>('/api/login/mobile/verify', { captcha, login_id }),
  loginCookie: (cookie: string) => post<AccountsResult>('/api/login/cookie', { cookie }),

  // 今日 / 便笺 / 同步
  today: (opts: { note?: boolean; all?: boolean } = {}) =>
    get<Briefing | Briefing[]>('/api/today', { note: opts.note ?? true, all: opts.all || undefined }),
  /** 全部刷新（便笺、角色、战绩、已有材料、抽卡记录，再加官方公告），result 是 RefreshResult。页面一律用 useRefresh().run()；
   *  /api/sync、/api/records/sync、/api/note/fetch、/api/plans/have/sync 这些单项接口后端还在（脚本和测试用），页面不再调用。 */
  refresh: () => post<JobRef>('/api/refresh'),
  note: () => get<NoteView>('/api/note'),
  /** 便笺提醒：设置、拉取频率说明、各账号后台状态（含人机验证暂停）和最近的提醒。只读，不请求米游社。 */
  alerts: () => get<AlertStatus>('/api/alerts'),
  saveAlertSettings: (s: AlertSettings) => put<AlertStatus>('/api/alerts/settings', s),
  /** 发一条测试提醒（发行版走系统通知；网页版进提醒列表，轮询时用浏览器通知弹出）。 */
  testAlert: () => post<AlertEvent>('/api/alerts/test'),
  /** 公开数据（官方公告）的后台更新状态；wait>0 时最多等这么多秒、等更新完就返回。useLoad 用。 */
  background: (wait = 0) => get<BackgroundView>('/api/background', { wait }),

  // 角色、关卡
  characters: () => get<CharactersResponse>('/api/characters'),
  character: (name: string) => get<CharacterDetail>(`/api/characters/${enc(name)}`),
  scene: (kind: string, q: { floor?: string; schedule?: number; keyword?: string; domain_type?: string } = {}) =>
    get<SceneResponse>(`/api/scenes/${enc(kind)}`, q),

  // 配队、养成优先级（local 直接返回；ai / both 返回任务，result 同样是 {local?, ai?}）
  advise: (req: AdviseRequest) => post<Dual<Advice> | JobRef>('/api/advise', req),
  /** 一个队伍的手法导出为 BetterGI 战斗策略（.txt）。 */
  adviseBettergi: (team: TeamPlan, mode: string) => api<Response>('POST', '/api/advise/bettergi', { body: { team, mode }, raw: true }),
  upgrade: (req: UpgradeRequest) => post<Dual<UpgradeAdvice> | JobRef>('/api/upgrade', req),

  // 养成计划
  plans: () => get<Cultivation>('/api/plans'),
  createPlan: (name: string) => post<Cultivation>('/api/plans', { name }),
  deletePlan: (name: string) => del<Cultivation>(`/api/plans/${enc(name)}`),
  renamePlan: (name: string, to: string) => post<Cultivation>(`/api/plans/${enc(name)}`, { rename: to }),
  usePlan: (name: string) => post<Cultivation>('/api/plans/current', { name }),
  /** 加入 / 替换一个条目（按 Entry 的当前值和目标值），返回更新后的计划数据。 */
  putEntry: async (plan: string, e: Entry) => {
    await put<EntryChange>(`/api/plans/${enc(plan)}/entries/${enc(e.name)}`, {
      kind: e.kind, level: e.level_to, from_level: e.level_from, ascended: e.ascended,
      talents: e.talents_to.join(','), from_talents: e.talents_from.join(','),
    })
    return get<Cultivation>('/api/plans')
  },
  deleteEntry: (plan: string, name: string, consume = false) =>
    del<Cultivation>(`/api/plans/${enc(plan)}/entries/${enc(name)}`, { consume }),
  fromUpgrade: (plan: string, top: number) => post<Cultivation>(`/api/plans/${enc(plan)}/from-upgrade`, {}, { top }),
  /** world_level 不给时后端用账号的（设置里指定的，或按冒险等阶推的）。 */
  planSummary: (plan: string, q: { daily_resin: number; world_level?: number; weekday?: number }) =>
    get<PlanResult>(`/api/plans/${enc(plan)}/summary`, q),
  /** 账号在用的世界等级、来源和可选范围。 */
  worldLevel: () => get<WorldLevel>('/api/world-level'),
  /** 设置里按账号指定世界等级，0 改回按冒险等阶自动取。 */
  setWorldLevel: (value: number) => put<WorldLevel>('/api/world-level', { value }),
  /** 改一种已有材料的数量，0 删除。 */
  putHave: (name: string, count: number) => put<Cultivation>('/api/plans/have', { name, count }),
  /** 从 GOOD（materials）、JSON 或 CSV 导入已有材料，后端直接合并保存。 */
  importHave: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<HaveImport>('POST', '/api/plans/have/import', { form })
  },

  // 抽卡
  gachaRecords: (pool?: string) => get<GachaRecord[]>('/api/gacha/records', { pool }),
  gachaStats: () => get<GachaStats>('/api/gacha/stats'),
  /** 用粘贴的祈愿历史链接单独拉取（不登录也能用）；用 stoken 拉取是全部刷新的一步。result 是 GachaFetchResult。 */
  gachaFetch: (url: string) => post<JobRef>('/api/gacha/fetch', { url }),
  gachaExportUrl: () => '/api/gacha/export',
  gachaImport: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<GachaImportResult>('POST', '/api/gacha/import', { form })
  },
  gachaPlan: (req: GachaPlanRequest) => post<GachaPlanResult>('/api/gacha/plan', req),
  /** 读旅行者札记（米游社，可能要人机验证）。result 是 LedgerFetchResult。 */
  gachaLedgerFetch: () => post<JobRef>('/api/gacha/ledger/fetch'),
  gachaAdvise: (req: GachaAdviseRequest) => post<Dual<GachaResult> | JobRef>('/api/gacha/advise', req),
  banners: (months = 6, predict = true) => get<BannersResponse>('/api/banners', { months, predict }),
  bannerHistory: (name: string) => get<BannerHistoryResponse>(`/api/banners/history/${enc(name)}`),

  // 体系规划：catalog 不做计算；plan 命中缓存时直接返回 SystemPlanResult，否则返回任务（result 同样是 SystemPlanResult）
  systemsCatalog: () => get<SystemsCatalog>('/api/systems/catalog'),
  systemsPlan: (req: SystemsPlanRequest) => post<SystemPlanResult | JobRef>('/api/systems/plan', req),
  /** 该抽谁：体系规划有缓存时直接返回结果，否则返回任务（result 同样是 PullAdviceResult）。 */
  pullAdvice: (req: PullAdviceRequest) => post<PullAdviceResult | JobRef>('/api/pull-advice', req),
  /** 本机的 AI 体系草稿（含没通过校验的、拒绝过的）和对话模型是否配置。 */
  systemsDrafts: () => get<SystemDrafts>('/api/systems/drafts'),
  /** 让大模型提体系草稿（任务，result 是 DraftsProposeResult）；没配对话模型时报 llm_not_configured。 */
  systemsDraftsPropose: (req: DraftsProposeRequest) => post<JobRef>('/api/systems/drafts/propose', req),
  systemsDraftReview: (id: string, review: 'draft' | 'accepted' | 'rejected') => post<DraftView>(`/api/systems/drafts/${enc(id)}/review`, { review }),
  /** 转成人工整理：只返回 systems.yaml 片段，不改文件。 */
  systemsPromote: (req: PromoteRequest) => post<PromoteResult>('/api/systems/promote', req),

  // 战绩
  record: (kind: string, period?: string) => get<RecordView>(`/api/records/${enc(kind)}`, { period }),

  // 背包
  inventory: () => get<Inventory>('/api/inventory'),
  /** 两步各做到哪了；还没有任何背包数据时也返回（各项为空）。 */
  inventoryStatus: () => get<BackpackStatus>('/api/inventory/status'),
  inventoryImport: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<InventoryImportResult>('POST', '/api/inventory/import', { form })
  },
  /** 上传截图 / 录屏识别（只收电脑 16:9 画面，手机比例直接 422）。result 是 OcrResult。 */
  inventoryOcrUpload: (files: File[], append: boolean) => {
    const form = new FormData()
    for (const f of files) form.append('files', f)
    return api<JobRef>('POST', '/api/inventory/ocr/upload', { form, query: { append: append || undefined } })
  },
  /** 本机路径识别：截图在这台电脑上时不用上传，也能识别已经裁好的详情面板。result 是 OcrResult。 */
  inventoryOcr: (path: string, append: boolean) => post<JobRef>('/api/inventory/ocr', { path, append }),
  inventoryOcrConfirm: (ids: string[], discard: string[], edits: Record<string, Record<string, unknown>>) =>
    post<InventoryImportResult>('/api/inventory/ocr/confirm', { ids, discard, edits }),
  /** result 是 EnkaResult。 */
  inventoryEnka: (uid: string) => post<JobRef>(`/api/inventory/enka/${enc(uid)}`),
  scanners: () => get<ScannerInfo>('/api/inventory/scanners'),
  /** result 是 InventoryImportResult。 */
  runScanner: (body: { scanner: string; exe: string; args: string }) => post<JobRef>('/api/inventory/scanners/run', body),

  // 评分（service/rating.py）：scope=owned 只在账号已有的角色里找「最适合」，all 在全部有培养方向的角色里找
  inventoryRatings: (scope: 'owned' | 'all' = 'owned') => get<ArtifactRatings>('/api/inventory/ratings', { scope }),
  artifactRatings: (index: number, scope: 'owned' | 'all' = 'owned') =>
    get<ArtifactAllRatings>(`/api/inventory/artifacts/${index}/ratings`, { scope }),
  ratingCriteria: () => get<RatingCriteria>('/api/ratings/criteria'),

  // 攻略问答
  ragSearch: (q: { q?: string; character?: string; scene?: string; min_version?: string; k?: number }) =>
    get<SearchResponse>('/api/rag/search', q),
  /** result 是 AskResult（没配模型时 llm=false，只有检索结果）。 */
  ask: (body: { question: string; characters?: string[]; scene?: string }) => post<JobRef>('/api/ask', body),
  /** 预览这个问题会附带的账号摘要（不调模型）；设置关着时 enabled=false。 */
  askContext: (q: { question?: string; character?: string }) => get<AccountContext>('/api/ask/context', q),
  /** 导出练度文本，给「复制」按钮用。 */
  askExport: (q: { format: 'md' | 'text'; brief?: boolean }) =>
    get<AccountText>('/api/ask/export', { format: q.format, brief: q.brief ? 'true' : undefined }),
  /** result 是 IndexResult。 */
  ragBuild: (what: 'game' | 'wiki') => post<JobRef>('/api/rag/build', { what }),
  /** result 是 IndexResult。 */
  ragImportGuide: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<JobRef>('POST', '/api/rag/guides', { form })
  },

  // 社区统计、设置、程序
  /** 返回 { enabled, abyss, theater }；开关关闭时 enabled=false 且不发请求。 */
  stats: (kind: 'abyss' | 'theater') => get<CommunityStats>(`/api/stats/${kind}`),
  config: () => get<ConfigItem[]>('/api/config'),
  setConfig: (key: string, value: string) => put<ConfigItem[]>(`/api/config/${enc(key)}`, { value }),
  /** result 是 ProbeResult[]。 */
  testConfig: () => post<JobRef>('/api/config/test'),
  /** 发行版才有（session.can_quit）。 */
  quit: () => post<void>('/api/app/quit'),
  importData: (path: string) => post<ImportDataResult>('/api/app/import-data', { path }),
}

/** advise / upgrade / gacha-advise：local 同步返回结果，ai / both 返回 job_id。 */
export function isJobRef(x: unknown): x is JobRef {
  return !!x && typeof x === 'object' && 'job_id' in (x as object)
}

// 培养方案（F21）：接口和类型在 proposals.ts
export { ProposalApi } from './proposals'
