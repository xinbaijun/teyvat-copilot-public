<script setup lang="ts">
/**
 * 登录米游社（PAGE_PROMPTS §3）：扫码（默认）/ 手机号验证码 / 从胡桃导入 Cookie。
 * - 二维码由用户点击「生成二维码」后才向米游社申请（打开页面不自动请求米游社）。
 * - 人机验证走全局 CaptchaBanner，由用户本人完成。
 * - 页面任何时候不显示 stoken / cookie；Cookie 输入框提交后立即清空。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { QrCode, Smartphone, ClipboardPaste, RefreshCw, ShieldCheck, Eye, EyeOff, CircleCheck, Loader } from 'lucide-vue-next'
import { Api } from '@/api/endpoints'
import { api, explain, MOCK } from '@/api/client'
import type { AccountsResult, AccountView, MobileSent, QrStatusEvent } from '@/api/types'
import { useJobs } from '@/stores/jobs'
import { useSession, accountName } from '@/stores/session'
import { useToasts } from '@/stores/toasts'
import { fmtCountdown } from '@/lib/format'
import Card from '@/components/Card.vue'
import PageBar from '@/components/PageBar.vue'
import Segmented from '@/components/Segmented.vue'
import Banner from '@/components/Banner.vue'
import JobProgress from '@/components/JobProgress.vue'

type Method = 'qr' | 'mobile' | 'cookie'
const router = useRouter()
const jobs = useJobs()
const session = useSession()
const toasts = useToasts()
const method = ref<Method>('qr')
const result = ref<AccountView[] | null>(null)
const live = ref('')

// ---------------- 扫码 ----------------
const qrJobId = ref<string | null>(null)
const qrJob = computed(() => jobs.jobs.find((j) => j.id === qrJobId.value) ?? null)
const qrSvg = ref('')
const qrState = ref<QrStatusEvent['state'] | 'idle' | 'loading'>('idle')
const qrText = ref('')
const qrError = ref('')
const qrRemain = ref(0)
const refreshBtn = ref<HTMLButtonElement | null>(null)
let qrTimer: ReturnType<typeof setInterval> | null = null

function startCountdown(secs: number) {
  qrRemain.value = secs
  if (qrTimer) clearInterval(qrTimer)
  qrTimer = setInterval(() => {
    qrRemain.value = Math.max(0, qrRemain.value - 1)
    if (qrRemain.value === 0 && (qrState.value === 'waiting' || qrState.value === 'scanned')) setQrState('expired', '二维码已过期')
  }, 1000)
}
async function setQrState(s: QrStatusEvent['state'], text: string) {
  qrState.value = s
  qrText.value = text
  live.value = text
  if (s === 'expired') {
    if (qrTimer) clearInterval(qrTimer)
    await nextTick()
    refreshBtn.value?.focus()
  }
}

async function startQr() {
  qrError.value = ''
  qrSvg.value = ''
  qrState.value = 'loading'
  qrText.value = '正在生成二维码…'
  let myId = ''
  const r = await jobs.run<AccountsResult>({
    title: '扫码登录', kind: 'login',
    start: Api.loginQr,
    onStart: (id) => { myId = id; qrJobId.value = id },
    onQr: (q) => {
      qrSvg.value = q.svg
      startCountdown(180) // 同 account/qr_login.py 的 timeout
    },
    onStatus: (s) => void setQrState(s.state, s.text),
    successText: '登录成功',
  })
  // 已经换了新二维码（旧任务被取消）：旧任务的结果不再影响界面
  if (myId && myId !== qrJobId.value) return
  if (qrTimer) clearInterval(qrTimer)
  if (r.ok) {
    onLoggedIn(r.result.accounts)
  } else if (r.code !== 'cancelled') {
    qrState.value = 'error'
    qrError.value = r.summary || r.message
  } else {
    qrState.value = 'idle'
  }
}
async function refreshQr() {
  if (qrJobId.value && qrJob.value?.status === 'running') {
    // 同一个登录任务里换新二维码（POST /api/login/qr/{job_id}/refresh），不刷新整个页面
    qrState.value = 'loading'
    qrText.value = '正在生成新的二维码…'
    try {
      await Api.loginQrRefresh(qrJobId.value)
      return
    } catch {
      await jobs.cancel(qrJobId.value)
    }
  }
  void startQr()
}
/** 只在 mock 模式（VITE_MOCK=1）下用；生产构建里 MOCK 是常量 false，这段会被整个删掉。 */
async function mockAction(a: 'scan' | 'confirm' | 'expire') {
  if (!MOCK || !qrJobId.value) return
  await api('POST', `/api/mock/qr/${encodeURIComponent(qrJobId.value)}/${a}`)
}
const qrActive = computed(() => !!qrJob.value && (qrJob.value.status === 'running' || qrJob.value.status === 'waiting_captcha'))

// ---------------- 手机号 ----------------
const mobile = ref('')
const code = ref('')
const mobileErr = ref('')
const codeErr = ref('')
const cooldown = ref(0)
const sendJobId = ref<string | null>(null)
const verifyJobId = ref<string | null>(null)
const sendJob = computed(() => jobs.jobs.find((j) => j.id === sendJobId.value) ?? null)
const verifyJob = computed(() => jobs.jobs.find((j) => j.id === verifyJobId.value) ?? null)
const sending = computed(() => !!sendJob.value && (sendJob.value.status === 'running' || sendJob.value.status === 'waiting_captcha'))
const verifying = computed(() => !!verifyJob.value && (verifyJob.value.status === 'running' || verifyJob.value.status === 'waiting_captcha'))
const sent = ref(false)
const loginId = ref('')
const mobileMsg = ref('')
let cdTimer: ReturnType<typeof setInterval> | null = null
const mobileDigits = computed(() => mobile.value.replace(/\D/g, ''))

async function sendCode() {
  mobileErr.value = ''
  mobileMsg.value = ''
  if (!/^1\d{10}$/.test(mobileDigits.value)) {
    mobileErr.value = '手机号应该是 11 位数字，以 1 开头。'
    return
  }
  const r = await jobs.run<MobileSent>({
    title: '发送短信验证码', kind: 'login', start: () => Api.loginMobileSend(mobileDigits.value),
    onStart: (id) => (sendJobId.value = id), successText: '验证码已发送',
  })
  if (r.ok) {
    sent.value = true
    loginId.value = r.result.login_id
    mobileMsg.value = `验证码已发送到 ${mobileDigits.value.slice(0, 3)} **** ${mobileDigits.value.slice(-4)}。`
    live.value = mobileMsg.value
    cooldown.value = 60
    if (cdTimer) clearInterval(cdTimer)
    cdTimer = setInterval(() => {
      cooldown.value = Math.max(0, cooldown.value - 1)
      if (!cooldown.value && cdTimer) clearInterval(cdTimer)
    }, 1000)
  } else if (r.code === 'captcha_cancelled' || r.code === 'cancelled' || r.code === 'timeout') {
    mobileMsg.value = '已取消人机验证，短信没有发送。'
  } else {
    mobileErr.value = r.message
  }
}
async function verify() {
  codeErr.value = ''
  if (!/^\d{6}$/.test(code.value.trim())) {
    codeErr.value = '验证码是 6 位数字。'
    return
  }
  const r = await jobs.run<AccountsResult>({
    title: '手机号登录', kind: 'login', steps: ['登录', '保存账号'],
    start: () => Api.loginMobileVerify(code.value.trim(), loginId.value),
    onStart: (id) => (verifyJobId.value = id), successText: '登录成功',
  })
  if (r.ok) onLoggedIn(r.result.accounts)
  else codeErr.value = r.summary || r.message
}

// ---------------- 胡桃 Cookie ----------------
const cookie = ref('')
const showCookie = ref(false)
const cookieErr = ref('')
const importing = ref(false)
async function importCookie() {
  cookieErr.value = ''
  const value = cookie.value
  cookie.value = '' // 提交后立即清空，不在页面上留存
  showCookie.value = false
  if (!value.trim()) {
    cookieErr.value = '输入框是空的：先在胡桃工具箱里复制 Cookie，再粘贴到这里。'
    return
  }
  importing.value = true
  try {
    const r = await Api.loginCookie(value)
    toasts.push({ tone: 'success', text: `导入成功，绑定了 ${r.accounts.length} 个 UID` })
    onLoggedIn(r.accounts)
  } catch (e) {
    const x = explain(e)
    const f = (e as { fields?: unknown }).fields
    const fieldMsg = f && typeof f === 'object' ? (f as Record<string, string>).cookie : undefined
    cookieErr.value = fieldMsg ?? `${x.title}：${x.message}`
  } finally {
    importing.value = false
  }
}

// ---------------- 登录成功 ----------------
const pickUid = ref('')
async function onLoggedIn(accounts: AccountView[]) {
  result.value = accounts
  pickUid.value = accounts[0]?.uid ?? ''
  live.value = `登录成功，绑定了 ${accounts.length} 个 UID`
  try {
    await session.refreshAccounts()
  } catch {
    /* 列表稍后再读 */
  }
  await nextTick()
  document.querySelector<HTMLElement>('#login-result input[type="radio"]:checked')?.focus()
}
async function enter() {
  if (!pickUid.value) return
  try {
    await session.switchTo(pickUid.value)
    router.push('/today')
  } catch (e) {
    toasts.push({ tone: 'danger', text: `设为当前账号没有成功：${explain(e).message}` })
  }
}

watch(method, (m, old) => {
  if (old === 'qr' && qrActive.value && qrJobId.value) void jobs.cancel(qrJobId.value)
  void m
})
onBeforeUnmount(() => {
  if (qrTimer) clearInterval(qrTimer)
  if (cdTimer) clearInterval(cdTimer)
  if (qrActive.value && qrJobId.value) void jobs.cancel(qrJobId.value)
})

const stateLabel: Record<string, string> = {
  idle: '还没有生成二维码', loading: '正在生成二维码', waiting: '等待扫码', scanned: '已扫码，等待确认', confirmed: '已确认，正在登录',
  expired: '已过期', success: '登录成功', cancelled: '已取消', error: '出错了',
}
</script>

<template>
  <div>
    <PageBar summary="添加米游社账号。登录后凭证只保存在这台电脑上，不会上传到任何地方。">
      <template #actions>
        <RouterLink to="/accounts" class="btn">返回账号管理</RouterLink>
      </template>
    </PageBar>

    <div class="sr-only" aria-live="polite">{{ live }}</div>

    <section v-if="result" id="login-result" class="card-like stack-sm" aria-labelledby="ok-t">
      <h2 id="ok-t" class="subtitle row-tight"><CircleCheck :size="18" class="ok" aria-hidden="true" />登录成功，绑定了 {{ result.length }} 个 UID</h2>
      <fieldset class="uids">
        <legend class="label">选一个作为当前账号</legend>
        <label v-for="a in result" :key="a.uid" class="check uidrow">
          <input v-model="pickUid" type="radio" name="pick-uid" :value="a.uid" />
          <span class="strong">{{ accountName(a) }}</span>
          <span class="mono t2">UID {{ a.uid }}</span>
          <span class="t2">{{ a.region_name }} · Lv.{{ a.level }}</span>
        </label>
      </fieldset>
      <div class="row">
        <button type="button" class="btn btn-primary" :disabled="!pickUid" @click="enter">设为当前账号并进入今日简报</button>
        <button type="button" class="btn" @click="result = null">再登录一个账号</button>
      </div>
    </section>

    <template v-else>
      <Segmented
        v-model="method"
        label="登录方式"
        :options="[{ value: 'qr', label: '扫码登录' }, { value: 'mobile', label: '手机号' }, { value: 'cookie', label: '从胡桃导入' }]"
      />

      <!-- 扫码 -->
      <div v-if="method === 'qr'" class="grid12 sec">
        <div class="span-5">
          <Card title="二维码" :icon="QrCode">
            <div class="qrbox" :aria-busy="qrState === 'loading'">
              <div class="qr" :class="{ expired: qrState === 'expired' }">
                <!-- 后端生成的二维码 SVG 用 <img> + data URL 显示（不用 v-html），外层白底保证亮暗都能扫 -->
                <img v-if="qrSvg" class="svg" :src="'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(qrSvg)" alt="米游社登录二维码" />
                <span v-else-if="qrState === 'loading'" class="skeleton qrsk" aria-hidden="true" />
                <div v-else class="qrempty">
                  <QrCode :size="32" aria-hidden="true" />
                  <button type="button" class="btn btn-primary" @click="startQr">生成二维码</button>
                  <span class="caption t3">会请求米游社，可能需要人机验证</span>
                </div>
                <div v-if="qrState === 'expired'" class="overlay"><span class="strong">已过期</span></div>
              </div>
              <p class="qst" :class="`s-${qrState}`">
                <Loader v-if="qrState === 'loading' || qrState === 'confirmed'" :size="14" class="spin" aria-hidden="true" />
                <span class="dot" aria-hidden="true" />
                <span>{{ qrText || stateLabel[qrState] }}</span>
              </p>
              <p v-if="qrSvg && (qrState === 'waiting' || qrState === 'scanned')" class="caption t2">二维码 {{ fmtCountdown(qrRemain) }} 后过期</p>
              <button v-if="qrSvg || qrState === 'error'" ref="refreshBtn" type="button" class="btn" :class="{ 'btn-primary': qrState === 'expired' }" @click="refreshQr">
                <RefreshCw :size="16" aria-hidden="true" />刷新二维码
              </button>
              <p v-if="qrError" class="field-error" role="alert">{{ qrError }}</p>
            </div>
            <div v-if="MOCK && qrActive && qrSvg" class="mockbar" role="group" aria-label="模拟手机操作（演示模式）">
              <span class="caption t2">演示模式：模拟手机上的操作</span>
              <div class="row">
                <button type="button" class="btn btn-sm" @click="mockAction('scan')">扫码</button>
                <button type="button" class="btn btn-sm" @click="mockAction('confirm')">在手机上确认</button>
                <button type="button" class="btn btn-sm" @click="mockAction('expire')">让二维码过期</button>
              </div>
            </div>
          </Card>
        </div>
        <div class="span-7">
          <Card title="用米游社 App 扫码" :icon="Smartphone">
            <ol class="steps">
              <li>打开米游社 App，点右上角扫一扫。</li>
              <li>扫描左边的二维码，在手机上确认登录。</li>
            </ol>
            <p class="t2 prose plainnote">登录后凭证只保存在这台电脑的 <code>data/accounts/</code>（权限 600），不会上传到任何地方。</p>
            <p class="t2 prose note"><ShieldCheck :size="14" aria-hidden="true" /> 如果米游社要求人机验证，页面顶部会出现提示条，由你本人完成。</p>
            <JobProgress v-if="qrJob && qrJob.status !== 'done' && qrJob.status !== 'running'" :job="qrJob" />
          </Card>
        </div>
      </div>

      <!-- 手机号 -->
      <div v-else-if="method === 'mobile'" class="sec">
        <Card title="手机号验证码登录" :icon="Smartphone">
          <form class="mform" novalidate @submit.prevent="verify">
            <div class="field">
              <label for="m-phone">手机号</label>
              <div class="row">
                <input
                  id="m-phone"
                  v-model="mobile"
                  class="input phone"
                  type="tel"
                  inputmode="numeric"
                  autocomplete="tel"
                  placeholder="138 0000 0000"
                  maxlength="13"
                  :aria-invalid="mobileErr ? 'true' : undefined"
                  :aria-describedby="mobileErr ? 'm-phone-err' : 'm-phone-help'"
                />
                <button type="button" class="btn" :disabled="sending || cooldown > 0" :aria-disabled="sending || cooldown > 0" @click="sendCode">
                  <Loader v-if="sending" :size="16" class="spin" aria-hidden="true" />
                  {{ sending ? '发送中…' : cooldown > 0 ? `重新发送（${cooldown} 秒）` : sent ? '重新发送' : '发送验证码' }}
                </button>
              </div>
              <p v-if="mobileErr" id="m-phone-err" class="field-error" role="alert">{{ mobileErr }}</p>
              <p v-else id="m-phone-help" class="caption t3">会请求米游社，可能需要人机验证</p>
              <p v-if="mobileMsg" class="caption t2" role="status">{{ mobileMsg }}</p>
            </div>
            <div class="field">
              <label for="m-code">验证码</label>
              <div class="row">
                <input
                  id="m-code"
                  v-model="code"
                  class="input code"
                  inputmode="numeric"
                  autocomplete="one-time-code"
                  maxlength="6"
                  placeholder="6 位数字"
                  :aria-invalid="codeErr ? 'true' : undefined"
                  :aria-describedby="codeErr ? 'm-code-err' : undefined"
                />
                <button type="submit" class="btn btn-primary" :disabled="verifying || !sent" :aria-disabled="verifying || !sent">
                  <Loader v-if="verifying" :size="16" class="spin" aria-hidden="true" />{{ verifying ? '登录中…' : '登录' }}
                </button>
              </div>
              <p v-if="codeErr" id="m-code-err" class="field-error" role="alert">{{ codeErr }}</p>
            </div>
          </form>
          <p class="t2 prose plainnote">说明：发送短信时米游社可能要求人机验证，页面顶部会出现提示条，由你本人完成。</p>
          <JobProgress v-if="verifyJob && verifyJob.status !== 'done'" :job="verifyJob" />
        </Card>
      </div>

      <!-- 胡桃 Cookie -->
      <div v-else class="sec">
        <Card title="从胡桃工具箱导入" :icon="ClipboardPaste">
          <form class="stack-sm" novalidate @submit.prevent="importCookie">
            <p class="t2 prose">在胡桃工具箱的账号列表里点「复制 Cookie」，粘贴到下面。内容只发到本机后端，提交后输入框会立即清空，页面不会再显示它。</p>
            <div class="field">
              <label for="ck">Cookie</label>
              <textarea
                id="ck"
                v-model="cookie"
                class="textarea ck"
                :class="{ masked: !showCookie }"
                rows="4"
                autocomplete="off"
                autocapitalize="off"
                spellcheck="false"
                placeholder="粘贴胡桃复制的 Cookie"
                :aria-invalid="cookieErr ? 'true' : undefined"
                :aria-describedby="cookieErr ? 'ck-err' : undefined"
              />
              <p v-if="cookieErr" id="ck-err" class="field-error" role="alert">{{ cookieErr }}</p>
            </div>
            <div class="row">
              <button type="button" class="btn btn-sm" :aria-pressed="showCookie" @click="showCookie = !showCookie">
                <EyeOff v-if="showCookie" :size="14" aria-hidden="true" /><Eye v-else :size="14" aria-hidden="true" />{{ showCookie ? '遮挡内容' : '显示内容' }}
              </button>
              <span class="spacer" />
              <button type="submit" class="btn btn-primary" :disabled="importing">
                <Loader v-if="importing" :size="16" class="spin" aria-hidden="true" />{{ importing ? '导入中…' : '导入账号' }}
              </button>
            </div>
          </form>
        </Card>
      </div>

      <Banner v-if="method !== 'cookie'" tone="info" class="sec" title="人机验证由你本人完成">
        本工具不会自动识别验证码。需要验证时页面顶部会出现提示条，点「开始验证」后才会加载极验。
      </Banner>
    </template>
  </div>
</template>

<style scoped>
.card-like { background: var(--surface); border-radius: var(--radius-md); box-shadow: var(--shadow-1); padding: var(--space-5); }
.sec { margin-top: var(--space-5); }
.ok { color: var(--success-fg); }
.uids { border: 0; padding: 0; margin: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.uids legend { margin-bottom: var(--space-3); }
.uidrow { gap: var(--space-4); }
.qrbox { display: flex; flex-direction: column; align-items: center; gap: var(--space-3); text-align: center; }
.qr { position: relative; width: 240px; height: 240px; display: flex; align-items: center; justify-content: center; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-md); }
.qr .svg { width: 224px; height: 224px; display: block; padding: 8px; background: white; border-radius: var(--radius-sm); } /* 二维码需要白底黑码，亮暗主题都一样 */
.qr.expired .svg { opacity: 0.3; }
.qrsk { width: 224px; height: 224px; }
.qrempty { display: flex; flex-direction: column; align-items: center; gap: var(--space-3); color: var(--text-3); padding: var(--space-4); }
.overlay { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; }
.overlay span { background: var(--surface-raised); padding: var(--space-2) var(--space-4); border-radius: var(--radius-sm); box-shadow: var(--shadow-2); }
.qst { display: inline-flex; align-items: center; gap: var(--space-2); margin: 0; font-weight: var(--fw-strong); }
.dot { width: 8px; height: 8px; border-radius: var(--radius-full); background: var(--text-3); }
.s-waiting .dot { background: var(--info-fg); }
.s-scanned .dot, .s-confirmed .dot { background: var(--warning-fg); }
.s-success .dot { background: var(--success-fg); }
.s-expired .dot, .s-error .dot { background: var(--danger-fg); }
.mockbar { margin-top: var(--space-4); padding: var(--space-3); border: 1px dashed var(--border-strong); border-radius: var(--radius-md); display: flex; flex-direction: column; gap: var(--space-2); }
.steps { margin: 0 0 var(--space-4); padding-left: 1.4em; display: flex; flex-direction: column; gap: var(--space-2); }
.note { margin-top: var(--space-3); display: flex; gap: var(--space-2); align-items: flex-start; }
.note svg { margin-top: 4px; flex: none; }
.plainnote { margin-top: var(--space-3); }
.mform { display: flex; flex-direction: column; gap: var(--space-5); max-width: 560px; }
.phone { width: 200px; }
.code { width: 140px; letter-spacing: 0.1em; }
.ck { width: 100%; font-family: var(--font-mono); font-size: var(--fs-caption); }
.ck.masked { -webkit-text-security: disc; }
.btn { text-decoration: none; }
</style>
