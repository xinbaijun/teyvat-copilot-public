"""社区公开数据：不碰米游社接口，只读第三方公开服务。

- net.py：共用的 HTTP 客户端：项目 User-Agent、两次请求之间限速、遇到 4xx/5xx 直接停止（不重试、不绕过拦截）。
- homa.py：胡桃数据库（Snap Hutao Remastered 的 homa 服务）的深渊、剧诗全服统计。条款里没有允许第三方调用，
  默认关闭，tc config set community.homa on 之后才会请求；缓存在 data/meta/community/。
- enka.py：Enka.Network 按 UID 读游戏内角色展柜（不需要登录，国服也能查），转成 GOOD 库存。
  按返回的 ttl 缓存，同一 UID 在 ttl 内不重复请求。

各来源的条款调研见 docs/PUBLIC_DATA_SOURCES.md。
"""
