import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import AvatarPlaceholder from '@/components/AvatarPlaceholder.vue'
import { avatarSrc, baseName, loadAvatarIndex, mockPortrait, resetAvatars } from '@/lib/avatars'
import { avatarIndex } from '@/api/mock/routes/assets'

afterEach(() => {
  resetAvatars()
  vi.unstubAllGlobals()
})

describe('角色头像（§5.7）', () => {
  it('名单里有的角色显示本机地址的图片，加载完成后盖住文字', async () => {
    resetAvatars(['胡桃'])
    const w = mount(AvatarPlaceholder, { props: { name: '胡桃', el: '火', rarity: 5, size: 56 } })
    const img = w.find('img')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe(`/api/assets/avatar/${encodeURIComponent('胡桃')}`)
    expect(img.attributes('alt')).toBe('')
    expect(w.find('.ch').text()).toBe('胡') // 加载前文字占位还在
    expect(w.classes()).not.toContain('has-img')
    await img.trigger('load')
    expect(w.classes()).toContain('has-img')
  })

  it('图片加载失败就回到文字占位，之后不再请求', async () => {
    resetAvatars(['胡桃'])
    const w = mount(AvatarPlaceholder, { props: { name: '胡桃', el: '火' } })
    await w.find('img').trigger('error')
    await nextTick()
    expect(w.find('img').exists()).toBe(false)
    expect(w.find('.ch').text()).toBe('胡')
    expect(avatarSrc('胡桃')).toBeNull()
  })

  it('不在名单里、或不是角色（账号）时只显示文字', () => {
    resetAvatars(['胡桃'])
    expect(mount(AvatarPlaceholder, { props: { name: '钟离' } }).find('img').exists()).toBe(false)
    expect(mount(AvatarPlaceholder, { props: { name: '胡桃', portrait: false } }).find('img').exists()).toBe(false)
  })

  it('带元素后缀的名字对上战绩里的基础名', () => {
    resetAvatars(['旅行者'])
    expect(baseName('旅行者（岩）')).toBe('旅行者')
    expect(avatarSrc('旅行者（岩）')).toBe(`/api/assets/avatar/${encodeURIComponent('旅行者（岩）')}`)
  })

  it('非装饰时整块是 role=img，可访问名称是名字 + 元素 + 星级；装饰时整块 aria-hidden', () => {
    resetAvatars(['胡桃'])
    const w = mount(AvatarPlaceholder, { props: { name: '胡桃', el: '火', rarity: 5, decorative: false } })
    expect(w.attributes('role')).toBe('img')
    expect(w.attributes('aria-label')).toBe('胡桃，火元素，5 星')
    expect(w.find('img').attributes('aria-hidden')).toBe('true')
    const d = mount(AvatarPlaceholder, { props: { name: '胡桃' } })
    expect(d.attributes('aria-hidden')).toBe('true')
  })

  it('名单从 /api/assets/avatars 取一次；取不到时全部文字占位', async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify({ names: ['胡桃'], source: 'x' }), { status: 200 }))
    vi.stubGlobal('fetch', fetch)
    await loadAvatarIndex()
    await loadAvatarIndex()
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(String((fetch.mock.calls[0] as unknown[])[0])).toBe('/api/assets/avatars')
    expect(avatarSrc('胡桃')).not.toBeNull()
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
    resetAvatars()
    await loadAvatarIndex()
    expect(avatarSrc('胡桃')).toBeNull()
  })

  it('没拥有的角色也有头像：名单是随包快照里的全部角色，体系规划、抽卡规划里一样显示图片', async () => {
    // 后端名单 = 随包快照（全部角色）+ 战绩里的新角色；这里的账号只有胡桃，钟离、那维莱特没拥有
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ names: ['胡桃', '钟离', '那维莱特'], source: 'x' }), { status: 200 })))
    await loadAvatarIndex(true)
    const w = mount(AvatarPlaceholder, { props: { name: '那维莱特', el: '水', rarity: 5, size: 24 } })
    const img = w.find('img')
    expect(img.attributes('src')).toBe(`/api/assets/avatar/${encodeURIComponent('那维莱特')}`)
    expect(img.attributes('alt')).toBe('')
    expect(w.attributes('title')).toBe('那维莱特')
    await img.trigger('load')
    expect(w.classes()).toContain('has-img')
    // 名单外（快照之后的新角色、没同步战绩）照旧文字占位
    const n = mount(AvatarPlaceholder, { props: { name: '新角色', size: 24 } })
    expect(n.find('img').exists()).toBe(false)
    expect(n.find('.ch').text()).toBe('新')
  })

  it('mock 的名单含没拥有的角色，图片是本地生成的 SVG（mock 不带游戏美术）', () => {
    const idx = avatarIndex()
    expect(idx.names).toContain('胡桃')
    expect(idx.names).toContain('迪卢克') // 没拥有
    expect(idx.names).not.toContain('班尼特') // 留一个演示文字占位
    expect(mockPortrait('胡桃')).toMatch(/^data:image\/svg\+xml/)
  })
})
