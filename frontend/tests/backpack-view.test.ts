/**
 * 背包页的两步：步骤卡在三种状态下（什么都没有 / 只同步了米游社 / 两步都做了，外加闲置部分过期）、物品表的来源标签和筛选、
 * 上传截图时手机比例被拒的提示；以及 lib/backpack 的小工具。数据用 mock（结构和后端一致，mock-schema 测试会校验）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import { scenario } from '@/api/mock/state'
import { backpackStatus, inventoryView } from '@/api/mock/routes/inventory'
import { sourceMatches, splitUpload, stepSummary } from '@/lib/backpack'

const api = {
  inventory: vi.fn(),
  inventoryStatus: vi.fn(),
  inventoryOcrUpload: vi.fn(),
}
vi.mock('@/api/endpoints', () => ({
  Api: {
    inventory: () => api.inventory(),
    inventoryStatus: () => api.inventoryStatus(),
    inventoryOcrUpload: (...a: unknown[]) => api.inventoryOcrUpload(...a),
    scanners: () => Promise.resolve({ available: false, reason: '扫描器只能在 Windows 上运行', scanners: {}, paths: {} }),
    inventoryRatings: () => new Promise(() => {}),
    refresh: vi.fn(),
    background: vi.fn(),
  },
}))

function setScenario(s: { empty?: boolean; backpackStep1?: boolean; backpackStale?: boolean }) {
  scenario.empty = !!s.empty
  scenario.backpackStep1 = !!s.backpackStep1
  scenario.backpackStale = !!s.backpackStale
}

async function show(s: Parameters<typeof setScenario>[0]) {
  setScenario(s)
  api.inventoryStatus.mockResolvedValue(backpackStatus())
  if (s.empty) api.inventory.mockRejectedValue(new ApiError('no_data', '还没有背包数据', 404))
  else api.inventory.mockResolvedValue(inventoryView())
  setActivePinia(createPinia())
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
  const { default: InventoryView } = await import('@/views/InventoryView.vue')
  const w = mount(InventoryView, {
    attachTo: document.body,
    global: { plugins: [router], stubs: { RatingSources: true, ArtifactRatingsDialog: true, ArtifactBestFor: true } },
  })
  await flushPromises()
  return w
}

afterEach(() => {
  setScenario({})
  document.body.innerHTML = ''
})

describe('背包页：两步', () => {
  it('什么都没有：两步都没做，不显示合并统计，物品页引导先做第 1 步', async () => {
    const w = await show({ empty: true })
    expect(w.get('[data-testid="step1-state"]').text()).toContain('还没同步过')
    expect(w.get('[data-testid="step2-state"]').text()).toContain('先做第 1 步')
    expect(w.find('[data-testid="merge-stats"]').exists()).toBe(false)
    expect(w.find('[data-testid="step2-stale"]').exists()).toBe(false)
    expect(w.text()).toContain('米游社不提供背包里闲置的圣遗物和武器')
    expect(w.text()).toContain('先按上面第 1 步同步米游社')
    expect(w.find('[data-testid="way-scanner"]').exists()).toBe(false) // 不是 Windows：不显示扫描器入口，只说明在哪用
    expect(w.get('[data-testid="step2"]').text()).toContain('tc inventory autoscan')
    w.unmount()
  })

  it('只同步了米游社：第 1 步有时间和件数，第 2 步提示只有身上的装备，物品全标「米游社」', async () => {
    const w = await show({ backpackStep1: true })
    expect(w.get('[data-testid="step1-state"]').text()).toMatch(/上次同步 .+：角色 10 个，身上武器 10 把、圣遗物 50 件/)
    expect(w.get('[data-testid="step2-state"]').text()).toContain('现在背包里只有角色身上的装备')
    expect(w.get('[data-testid="merge-stats"]').text()).toContain('身上装备 60 件（米游社）· 闲置 0 件')
    const tags = w.findAll('tbody tr td .src')
    expect(tags.length).toBeGreaterThan(0)
    expect(tags.every((t) => t.text() === '米游社')).toBe(true)
    w.unmount()
  })

  it('两步都做了：上次补充时间和来源，合并统计含两边都有的件数，来源可以筛选', async () => {
    const w = await show({})
    expect(w.get('[data-testid="step2-state"]').text()).toMatch(/上次补充 .+：圣遗物 \d+ 件、武器 \d+ 把，来自识别、导入/)
    expect(w.find('[data-testid="step2-stale"]').exists()).toBe(false)
    const stats = w.get('[data-testid="merge-stats"]').text()
    expect(stats).toContain('身上装备 60 件（米游社）· 闲置 80 件（识别 / 导入）')
    expect(stats).toContain('件两边都有，已合成一件')
    expect(stats).toContain('装备者以米游社为准')
    const cells = () => w.findAll('tbody tr td .src').map((t) => t.text())
    expect(cells()).toContain('米游社识别')
    await w.get('[data-testid="filter-source"]').setValue('import')
    expect(cells().length).toBeGreaterThan(0)
    expect(cells().every((t) => t === '导入')).toBe(true)
    await w.get('[data-testid="filter-source"]').setValue('both')
    expect(cells().every((t) => t === '米游社识别')).toBe(true)
    w.unmount()
  })

  it('闲置部分很久没补：提醒多少天没补了', async () => {
    const w = await show({ backpackStale: true })
    expect(w.get('[data-testid="step2-stale"]').text()).toContain('闲置物品 45 天没补了')
    w.unmount()
  })

  it('上传手机截图：后端拒绝时明确说只支持电脑 16:9', async () => {
    const w = await show({})
    await w.get('[data-testid="way-upload"]').trigger('click')
    await flushPromises()
    const input = w.get('[data-testid="ocr-upload"] input[type="file"]')
    const file = new File(['x'], 'IMG_phone.png', { type: 'image/png' })
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    expect(w.get('[data-testid="up-picked"]').text()).toContain('已选 1 个')
    api.inventoryOcrUpload.mockRejectedValue(new ApiError('invalid_input', '目前只支持电脑 16:9 画面，手机/iPad 适配开发中：IMG_phone.png（1170×2532）不是 16:9', 422, '在电脑上截游戏全屏'))
    await w.get('[data-testid="up-start"]').trigger('click')
    await flushPromises()
    expect(api.inventoryOcrUpload).toHaveBeenCalledWith([file], false)
    const err = w.get('[data-testid="ocr-bad-layout"]').text()
    expect(err).toContain('画面比例不支持')
    expect(err).toContain('目前只支持电脑 16:9 画面，手机/iPad 适配开发中')
    w.unmount()
  })
})

describe('lib/backpack', () => {
  it('来源筛选', () => {
    expect(sourceMatches(['mihoyo', 'ocr'], 'both')).toBe(true)
    expect(sourceMatches(['mihoyo'], 'both')).toBe(false)
    expect(sourceMatches(['scanned'], 'ocr')).toBe(false)
    expect(sourceMatches(['import'], '')).toBe(true)
  })
  it('顶部一句话统计', () => {
    setScenario({})
    expect(stepSummary(backpackStatus())).toMatch(/^身上装备 60 件（米游社） · 闲置 80 件（识别 \/ 导入） · 上次补充 /)
    setScenario({ backpackStep1: true })
    expect(stepSummary(backpackStatus())).toBe('身上装备 60 件（米游社） · 闲置物品还没补')
    setScenario({ empty: true })
    expect(stepSummary(backpackStatus())).toBe('')
  })
  it('上传前检查类型、大小和个数', () => {
    const big = new File([new Uint8Array(3 * 2 ** 20)], 'big.png')
    const r = splitUpload([new File(['x'], 'a.png'), new File(['x'], 'b.MP4'), new File(['x'], 'c.txt'), big],
      { image_mb: 2, video_mb: 2048, max_files: 500, image_exts: ['.png'], video_exts: ['.mp4'] })
    expect(r.ok.map((f) => f.name)).toEqual(['a.png', 'b.MP4'])
    expect(r.problems).toHaveLength(2)
    expect(r.problems[1]).toContain('超过截图的 2 MB 上限')
    const many = splitUpload([new File(['x'], 'a.png'), new File(['x'], 'b.png')], { image_mb: 20, video_mb: 2048, max_files: 1, image_exts: ['.png'], video_exts: [] })
    expect(many.ok).toHaveLength(1)
    expect(many.problems[0]).toContain('一次最多 1 个')
  })
})
