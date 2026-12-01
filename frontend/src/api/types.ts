/**
 * API 类型：从后端 OpenAPI 生成（`npm run gen:api` → schema.d.ts），这里只起别名，字段以 Python pydantic 模型为准。
 * 后端改了模型后：`uv run python -m teyvat_copilot.web.openapi` → `npm run gen:api` → `npm run typecheck`。
 *
 * 只有两类类型是手写的：
 * - 前端自己的组合类型（Dual、ModeChoice、ErrorCode…）；
 * - 长任务 SSE 事件（不在 OpenAPI 里，格式见 src/teyvat_copilot/web/jobs.py 的模块说明）。
 *
 * 约定：时间是 ISO 8601 字符串；Python 的 tuple 在 JSON 里是数组。
 */
import type { components } from './schema'

type S = components['schemas']

/**
 * 响应里的字段后端总会给（pydantic 序列化全部字段），但 OpenAPI 里用 default_factory 的字段不算必填。
 * Out<> 把它们（递归地）变成必填，页面不用到处写 `?.`；可以为空的字段仍然是 `| null`。
 */
export type Out<T> = T extends (infer U)[] ? Out<U>[] : T extends object ? { [K in keyof T]-?: Out<T[K]> } : T
/** 请求体：有默认值的字段都可以不传，K 是必须传的字段。 */
export type In<T, K extends keyof T = never> = Partial<T> & Pick<T, K>

// ---------- 通用 ----------
export interface ApiErrorBody {
  error: { code: ErrorCode; message: string; hint?: string; job_id?: string; fields?: { loc: string[]; message: string }[] }
}
export type ErrorCode =
  | 'not_logged_in' | 'no_account' | 'no_data' | 'captcha_cancelled' | 'captcha_rejected'
  | 'job_running' | 'llm_not_configured' | 'upstream_error' | 'feature_disabled' | 'invalid_input'
  | 'cancelled' | 'timeout' | 'network' | 'unauthorized' | 'forbidden' | 'not_found' | 'unavailable'
  | 'internal_error' | 'unknown'

/** 长任务：events 是 SSE 地址，poll 是轮询兜底地址（GET /api/jobs/{id}）。 */
export type JobRef = Out<S['JobStarted']>

/** 本地计算 / AI 推荐两种模式同时返回时的容器（AdviseResult、UpgradeResult、GachaAdvice）。 */
export interface Dual<T> { local?: T | null; ai?: T | null }

export type Mode = 'local' | 'ai'
export type ModeChoice = 'local' | 'ai' | 'both'

// ---------- 会话、账号 ----------
export type AccountView = Out<S['AccountView']>
export type SessionView = Out<S['SessionView']>
export type AccountsResult = Out<S['AccountsResult']>
export type MobileSent = Out<S['MobileSent']>
export type DoctorResult = Out<S['DoctorResult']>

// ---------- 实时便笺、今日简报 ----------
export type Expedition = Out<S['Expedition']>
export type Note = Out<S['Note']>
export type NoteView = Out<S['NoteView']>
export type Briefing = Out<S['Briefing']>
export type BackgroundView = Out<S['BackgroundView']>
export type BannerRow = Out<S['BannerRow']>
export type NoteExtras = Out<S['NoteExtras']>
export type GachaBlock = Out<S['GachaBlock']>
export type PityRow = Out<S['PityRow']>
export type NoticeBlock = Out<S['NoticeBlock']>
export type NoticeRow = Out<S['NoticeRow']>
export type EventRow = Out<S['EventRow']>
export type EventBlock = Out<S['EventBlock']>

// ---------- 便笺提醒 ----------
export type AlertStatus = Out<S['AlertStatus']>
export type AlertSettings = Out<S['AlertSettings']>
export type AlertEvent = Out<S['AlertEvent']>
export type WatchView = Out<S['WatchView']>
export type RefreshResult = Out<S['RefreshResult']>
export type SyncDone = Out<S['SyncDone']>

// ---------- 角色、背包（GOOD） ----------
export type CharacterView = Out<S['CharacterView']>
export type CharactersResponse = Out<S['CharactersView']>
export type CharacterDetail = Out<S['CharacterDetail']>
export type PanelCheck = Out<S['PanelCheck']>
export type SubStat = Out<S['SubStat']>
export type Artifact = Out<S['Artifact']>
export type Weapon = Out<S['Weapon']>
export type Inventory = Out<S['InventoryView']>
export type InventoryImportResult = Out<S['InventoryImportResult']>
export type OcrReviewItem = Out<S['OcrReviewItem']>
export type OcrResult = Out<S['OcrResult']>
export type ScannerInfo = Out<S['ScannerStatus']>
/** 背包两步的进度：米游社同步（身上的装备）、识别 / 导入（闲置的）、合并统计、闲置部分多久没补（service/backpack.py）。 */
export type BackpackStatus = Out<S['BackpackStatus']>
export type SourceStat = Out<S['SourceStat']>
export type IdleBatch = Out<S['IdleBatch']>
export type EnkaResult = Out<S['EnkaResult']>

// ---------- 关卡、配队、养成优先级 ----------
export type Enemy = Out<S['Enemy']>
export type Part = Out<S['Part']>
export type Scene = Out<S['Scene']>
export type SceneResponse = Out<S['SceneView']>
export type RotationStep = Out<S['RotationStep']>
export type Build = Out<S['Build']>
export type TeamPlan = Out<S['TeamPlan']>
export type Citation = Out<S['Citation']>
export type Advice = Out<S['Advice']>
export type Lineup = Out<S['Lineup']>
export type AdviseRequest = In<S['AdviseIn'], 'kind' | 'mode'>
export type UpgradeItem = Out<S['UpgradeItem']>
export type DomainToday = Out<S['DomainToday']>
export type UpgradeAdvice = Out<S['UpgradeAdvice']>
export type UpgradeRequest = In<S['UpgradeIn'], 'mode'>

// ---------- 养成计划 ----------
export type Entry = Out<S['Entry']>
export type EntryIn = In<S['EntryIn'], 'kind'>
export type EntryChange = Out<S['EntryChange']>
export type Plan = Out<S['Plan']>
export type Cultivation = Out<S['Cultivation']>
export type MaterialRow = Out<S['MaterialRow']>
export type PlanResult = Out<S['PlanResult']>
export type HaveInfo = Out<S['HaveInfo']>
/** 账号在用的世界等级和来源（cultivation/world.py），GET/PUT /api/world-level。 */
export type WorldLevel = Out<S['WorldLevel']>
export type HaveImport = Out<S['HaveImport']>
export type HaveSyncResult = Out<S['HaveSyncResult']>

// ---------- 抽卡 ----------
export type GachaRecord = Out<S['GachaRecord']>
export type FiveStar = Out<S['FiveStar']>
export type PoolStats = Out<S['PoolStats']>
export type GachaStats = Out<S['GachaStats']>
export type PityState = Out<S['PityState']>
export type PoolPity = Out<S['PoolPity']>
export type RadianceView = Out<S['RadianceView']>
export type GachaFetchResult = Out<S['GachaFetchResult']>
export type GachaImportResult = Out<S['GachaImportResult']>
export type Resources = Out<S['Resources']>
export type GachaPlanRequest = In<S['PlanIn'], 'resources'>
export type GachaPlanResult = Out<S['GachaPlanResult']>
export type TopUp = Out<S['TopUp']>
export type TopUpView = Out<S['TopUpView']>
export type IncomeView = Out<S['IncomeView']>
/** POST /api/gacha/ledger/fetch 任务 done 的 result（service.gacha.LedgerFetchResult；任务结果不进 openapi）。 */
export type LedgerFetchResult = { months: IncomeView['months']; income: IncomeView }
export type GachaItem = Out<S['GachaItem']>
export type GachaResult = Out<S['GachaResult']>
export type GachaAdviseRequest = In<S['GachaAdviseIn'], 'resources' | 'mode'>
export type BannerEvent = Out<S['BannerEvent']>
export type Phase = Out<S['Phase']>
export type UpHistory = Out<S['UpHistory']>
export type Rerun = Out<S['Rerun']>
export type BannersResponse = Out<S['BannersView']>
export type BannerHistoryResponse = Out<S['HistoryView']>

// ---------- 战绩 ----------
export type RecordView = Out<S['RecordView']>
export type RecordsSyncResult = Out<S['RecordsSyncResult']>
export type Member = Out<S['Member']>
export type AbyssView = Out<S['AbyssView']>
export type TheaterView = Out<S['TheaterView']>
export type StygianView = Out<S['StygianView']>
export type IndexView = Out<S['IndexView']>
export type Region = Out<S['Region']>

// ---------- 攻略问答 ----------
export type HitView = Out<S['HitView']>
export type SearchResponse = Out<S['SearchResult']>
export type IndexStats = Out<S['IndexStats']>
export type IndexResult = Out<S['IndexResult']>
export type AskResult = Out<S['AskResult']>
/** 问答附带的账号练度摘要（service/account_context.py）：text 就是发给模型的原文。 */
export type AccountContext = Out<S['AccountContext']>
export type AccountContextSection = Out<S['Section']>
/** 导出练度文本（Markdown / 纯文本，不含 UID）。 */
export type AccountText = Out<S['AccountText']>
/** 引用块（SourceQuote）要的字段：检索命中 HitView 和 AI 引用 Citation 都有。 */
export type Quote = Pick<Citation, 'title' | 'text' | 'kind' | 'source' | 'url' | 'author' | 'version' | 'license' | 'doc'>

// ---------- 评分 rating/score.py、service/rating.py（docs/BUILD_TARGETS.md） ----------
export type ArtifactScore = Out<S['ArtifactScore']>
export type ScoreItem = Out<S['ScoreItem']>
export type CharacterRating = Out<S['CharacterRating']>
/** Python 的 tuple[float, str] 在生成类型里成了 (string | number)[]，这里写回元组。 */
type Tiers = [number, string][]
export type RatingCriteria = Omit<Out<S['RatingCriteria']>, 'artifact_tiers' | 'character_tiers'> & { artifact_tiers: Tiers; character_tiers: Tiers }
export type ArtifactRating = Out<S['ArtifactRating']>
export type ArtifactRatings = Omit<Out<S['ArtifactRatings']>, 'criteria'> & { criteria: RatingCriteria }
export type ArtifactAllRatings = Omit<Out<S['ArtifactAllRatings']>, 'criteria'> & { criteria: RatingCriteria }

// ---------- 体系规划（systems/schema.py） ----------
export type SystemPlanResult = Out<S['SystemPlanResult']>
export type SystemsCatalog = Out<S['SystemsCatalog']>
/** resources 里有默认值的字段（星辉、保底……）都可以不传，保底后端从抽卡记录读。 */
export type SystemsPlanRequest = Omit<In<S['SystemsPlanIn']>, 'resources'> & { resources?: Partial<S['Resources']> | null }
export type SystemView = Out<S['SystemView']>
export type SystemCell = Out<S['Cell']>
export type ContentView = Out<S['ContentView']>
export type ContentPart = Out<S['ContentPart']>
export type CharacterValue = Out<S['CharacterValue']>
export type SystemScope = Out<S['Scope']>
export type Availability = Out<S['Availability']>
export type PullGroup = Out<S['PullGroup']>
export type GroupCost = Out<S['GroupCost']>
export type PullPlan = Out<S['PullPlan']>
export type PullAdvice = Out<S['PullAdvice']>

// ---------- 该抽谁（systems/advice.py） ----------
export type PullAdviceResult = Out<S['PullAdviceResult']>
/** resources 里有默认值的字段都可以不传，保底后端从抽卡记录读。 */
export type PullAdviceRequest = Omit<In<S['PullAdviceIn']>, 'resources'> & { resources?: Partial<S['Resources']> }
export type AdviceCandidate = Out<S['AdviceCandidate']>
export type AdvicePlan = Out<S['AdvicePlan']>
export type AdviceTrust = Out<S['AdviceTrust']>
export type AdviceBuildFirst = Out<S['AdviceBuildFirst']>
/** AI 体系草稿的审核、转成人工整理（§11.10） */
export type SystemDrafts = Out<S['SystemDrafts']>
export type DraftView = Out<S['DraftView']>
export type DraftsProposeResult = Out<S['DraftsProposeResult']>
export type DraftsProposeRequest = In<S['DraftsProposeIn']>
export type PromoteRequest = In<S['PromoteIn'], 'id' | 'name'>
export type PromoteResult = Out<S['PromoteResult']>

// ---------- 设置、全服统计 ----------
export type ConfigItem = Out<S['ConfigItem']>
export type ProbeResult = Out<S['ProbeResult']>
export type ImportDataResult = Out<S['ImportDataResult']>
export type CommunityStats = Out<S['StatsView']>

// ---------- 长任务（SSE 事件，见 web/jobs.py） ----------
export type JobView = Out<S['JobView']>
export type JobStatus = 'running' | 'waiting_captcha' | 'done' | 'error' | 'cancelled'
export interface ProgressEvent { step: string; index: number; total: number; message: string }
export interface LogEvent { level: 'info' | 'warning' | 'error'; message: string }
export interface CaptchaEvent {
  captcha_id: string; v4: boolean; params: Record<string, unknown>; what: string; expires_in: number; hint: string
}
export interface DoneEvent<T = unknown> { result: T; warnings: string[] }
/** 取消 / 超时时带 done_steps、pending_steps（步骤名），用来说明哪些步骤已经完成。 */
export interface ErrorEvent { code: ErrorCode | string; message: string; hint?: string; done_steps?: string[]; pending_steps?: string[] }
export interface QrEvent { svg: string }
export interface QrStatusEvent { state: 'waiting' | 'scanned' | 'confirmed' | 'expired' | 'success' | 'cancelled' | 'error' | string; text: string }
