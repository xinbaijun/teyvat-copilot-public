/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "1"：使用本地 mock 数据，不发任何网络请求 */
  readonly VITE_MOCK?: string
}
interface ImportMeta {
  readonly env: ImportMetaEnv
}
