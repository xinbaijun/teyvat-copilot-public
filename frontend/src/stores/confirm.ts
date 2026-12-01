/**
 * 全局确认框：删除账号、删除计划、用养成计算器反推材料之前都要确认，并写明后果（P4）。
 * 用法：if (await useConfirm().ask({ title, body, confirmText: '删除这个账号', danger: true })) { ... }
 */
import { defineStore } from 'pinia'
import { ref } from 'vue'

export interface ConfirmRequest {
  title: string
  body: string
  /** 具体动作，不用「确定」 */
  confirmText: string
  cancelText?: string
  danger?: boolean
}

export const useConfirm = defineStore('confirm', () => {
  const current = ref<(ConfirmRequest & { resolve: (ok: boolean) => void }) | null>(null)
  function ask(req: ConfirmRequest): Promise<boolean> {
    current.value?.resolve(false)
    return new Promise((resolve) => {
      current.value = { ...req, resolve }
    })
  }
  function answer(ok: boolean) {
    const c = current.value
    current.value = null
    c?.resolve(ok)
  }
  return { current, ask, answer }
})
