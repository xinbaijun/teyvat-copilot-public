/**
 * 极验脚本加载（TECH_STACK §4.3）。只在用户点「开始验证」后动态插入，这是页面唯一允许加载的外部脚本。
 * 地址与 account/geetest.py 的 GT_V3、GT_V4 一致。验证由用户本人完成，这里不做任何自动识别。
 */
export const GT_V3 = 'https://static.geetest.com/static/js/gt.0.5.2.js'
export const GT_V4 = 'https://static.geetest.com/v4/gt4.js'

const loaded = new Map<string, Promise<void>>()

function loadScript(src: string): Promise<void> {
  let p = loaded.get(src)
  if (!p) {
    p = new Promise<void>((resolve, reject) => {
      const s = document.createElement('script')
      s.src = src
      s.async = true
      s.onload = () => resolve()
      s.onerror = () => {
        loaded.delete(src)
        reject(new Error('极验脚本加载失败：检查网络，或浏览器插件是否拦截了 static.geetest.com。'))
      }
      document.head.appendChild(s)
    })
    loaded.set(src, p)
  }
  return p
}

export interface GeetestCallbacks {
  onReady: () => void
  onClose: () => void
}

type AnyObj = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

/** 打开极验弹层，用户完成后返回 getValidate() 的结果；用户关掉弹层时返回 null。 */
export async function solveGeetest(v4: boolean, params: Record<string, unknown>, cb: GeetestCallbacks): Promise<unknown | null> {
  await loadScript(v4 ? GT_V4 : GT_V3)
  const w = window as unknown as AnyObj
  return new Promise((resolve, reject) => {
    const bind = (obj: AnyObj) => {
      obj.onReady(() => {
        cb.onReady()
        obj.showCaptcha ? obj.showCaptcha() : obj.verify()
      })
      obj.onSuccess(() => resolve(obj.getValidate()))
      obj.onClose?.(() => {
        cb.onClose()
        resolve(null)
      })
      obj.onError((e: AnyObj) => reject(new Error(`极验报错：${e?.msg ?? e?.message ?? '未知原因'}`)))
    }
    if (v4) {
      if (typeof w.initGeetest4 !== 'function') return reject(new Error('极验 v4 脚本没有正确加载'))
      w.initGeetest4({ captchaId: params.captcha_id ?? params.gt, product: 'bind', language: 'zho', ...params }, bind)
    } else {
      if (typeof w.initGeetest !== 'function') return reject(new Error('极验 v3 脚本没有正确加载'))
      w.initGeetest({ gt: params.gt, challenge: params.challenge, offline: false, new_captcha: true, product: 'bind', lang: 'zh-cn' }, bind)
    }
  })
}
