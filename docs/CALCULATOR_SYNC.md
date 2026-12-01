# 养成计算器同步（已有材料、角色突破状态）

对应 GAP_ANALYSIS 推荐第 9 项、REQUIREMENTS F13。命令行默认不调用：`tc plan have-sync`、`tc sync --ascension` 执行前要确认（`--yes` 跳过）。
网页的「全部刷新」（用户点按钮）会调用：「角色同步」里调 `sync/avatar/list` 拿真实突破次数（失败只警告，按等级推算），
「已有材料」里调一次 `batch_compute` 反推背包（`service/sync.inventory_sync`，见下「全部刷新」一节）；和便笺、战绩共用一个
`RecordSession`，整次刷新最多一次人机验证——前面验证过的 challenge 计算器不认时直接报错，不再弹第二次。代码在 `src/teyvat_copilot/account/calculator.py`，CLI 在 `cli.py` 的 `cmd_plan_have_sync`、`sync_profile`。

下文胡桃源码路径都相对于 `reference/Snap.Hutao.Remastered/src/Snap.Hutao.Remastered/Snap.Hutao.Remastered/`。

## 1. 胡桃怎么做

### 接口（`ApiEndpoints.csv:29-38`，国服 `https://api-takumi.mihoyo.com/event/e20200928calculate/`）

| 端点 | 方法 | 胡桃用在哪 |
|---|---|---|
| `v3/batch_compute` | POST | 刷新背包（「从养成计算器刷新」），见下 |
| `v1/sync/avatar/list` | POST | 同步角色时拿突破次数 `promote_level` |
| `v1/avatar/list`、`v1/weapon/list` | POST | 刷新背包前拿「游戏里全部角色 / 4、5 星武器」的 id |
| `v1/sync/avatar/detail` | GET | `CalculateClient.GetAvatarDetailAsync`，Remastered 里没有调用方 |
| `v2/compute`、`v1/avatarSkill/list`、`v1/furniture/*` | — | Remastered 里没有调用方（养成计划的材料全部走离线计算器 `Service/Cultivation/Offline/OfflineCalculator.cs`，GAP_ANALYSIS 说的「离线 / 官方计算器切换」在 Remastered 里已经没有了） |

### 请求怎么组织（`Web/Hoyolab/Takumi/Event/Calculate/CalculateClient.cs`）

- **不签 DS**。`CalculateClient` 用的是 `HttpClientConfiguration.Default`（`Core/DependencyInjection/ServiceCollectionExtension.HttpClient.cs:65-72`）：只有胡桃自己的 UA 和 `x-hutao-*` 头，没有 `x-rpc-app_version`、`x-rpc-client_type`、DS。genshin.py 的 `request_calculator` 也不签 DS。
- **cookie**：`SetUserCookieAndFpHeader`（`Web/Hoyolab/HoyolabHttpRequestMessageBuilderExtension.cs:19-51`）。`batch_compute` 用 `CookieType.Cookie` = cookie_token + ltoken（`CalculateClient.cs:45`，`CookieType.cs:12`），其他端点只用 cookie_token（`account_id` + `cookie_token`）。
- **设备指纹**：账号有 `Fingerprint` 才带 `x-rpc-device_fp`（同上 `:45-48`），没有就不带；胡桃的指纹是另外注册的（`DeviceFpClient`），计算器本身不依赖它。
- **Referer**：`https://webstatic.mihoyo.com`（`ApiEndpoints.csv:89`）。
- **batch_compute 请求体**（`CalculateClient.cs:32-54`、`:251-261`）：`{"items": [AvatarPromotionDelta…], "region", "uid"}`。`uid`/`region` 只在 `syncInventory=true` 时带，带了服务端才会按背包算 `lack_num`。
  - `AvatarPromotionDelta`（`AvatarPromotionDelta.cs:15-46`）：`avatar_id`、`avatar_level_current`、`avatar_level_target`、`element_attr_id`、`skill_list`（`[{id: 技能 GroupId, level_current, level_target}]`）、`weapon`（`{id, level_current, level_target}`）、`from_user_sync`（默认 true）、`avatar_promote_level`。
  - 武器的突破次数 `PromotionDelta.WeaponPromoteLevel` 标了 `JsonIgnore`（`PromotionDelta.cs:17-18`），发不过去。
  - 技能取 `SkillDepot.CompositeSkillsNoInherents`：`Skills` 里参数多于 1 个的（排除冲刺）+ `EnergySkill`（`Model/Metadata/Avatar/SkillDepot.cs:25`）。
- **sync/avatar/list 请求体**（`CalculateClient.cs:56-97`、`:203-225`）：`{element_attr_ids: [], weapon_cat_ids: [], page, size: 20, uid, region}`，每页 20 个，不满 20 个就停；两页之间随机等 0~1 秒。
- **1034 和风控**：计算器请求**没有**任何 1034 / 极验处理。返回非 0 时 `ResponseValidator.TryValidate` 只弹出错误信息（`Web/Response/DefaultResponseValidator.cs:17-26`、`TypedResponseValidator.cs:33`）；`RetryIf1034` 只在战绩接口（`GameRecordClient`）里有。

### 「已有材料」怎么反推（`Service/Inventory/InventoryService.cs:110-143`、`Service/Inventory/PromotionDeltaFactory.cs:28-112`）

1. `PromotionDeltaFactory.GetAsync`：先调 `avatar/list`（`is_all=true`，游戏里全部角色）和 `weapon/list`（4、5 星），和元数据取交集；每个角色 1→90、三个天赋 1→10（`AvatarPromotionDelta.CreateForAvatarMaxConsumption`，`AvatarPromotionDelta.cs:65-79`），武器 1→90 依次塞进角色的 `weapon` 字段，武器比角色多时另起 `avatar_id=0` 的项。结果放内存缓存（`:30`），进程内只算一次。
2. `batch_compute(..., syncInventory: true)`，取 `overall_consume`。
3. 每种材料：**已有 = num − lack_num**（`InventoryService.cs:141`），整份替换这个计划的背包。

推不出来 / 不准的：

- **够用的材料只知道下限**：服务端的 `lack_num` 在已有 ≥ 需要时是 0，于是「已有」被截成 num。胡桃用「全部角色满级满天赋 + 全部武器满级」把 num 撑到最大，所以除了摩拉、经验书等少数材料外，几乎不会碰到上限。
- **计算里用不到的材料**：不在任何角色 / 武器养成里的物品（矿石、食材、角色本身没有的系列等）不会出现在 `overall_consume`。
- **无主的命星**：计算器只到 90 级，没有 95/100 级。
- **旅行者 / 奇偶**：胡桃的元数据里没有，交集时被跳过；但他们的材料大多和别人共用，影响不大。
- `lack_num` 是否考虑了低品级合成、经验书是否把低级书折算进去，源码看不出来（服务端行为）。

### 同步角色突破状态（`Service/AvatarInfo/AvatarInfoRepositoryOperation.cs:72-85`）

战绩接口不给角色突破次数，胡桃在同步角色时另外调 `sync/avatar/list`，按 id 把 `promote_level` 写进 `character.Base.PromoteLevel`，没拿到就记 0；旅行者跳过（`:79`）。

### 调用时机

都是手动：养成页的「从养成计算器刷新背包」命令（`ViewModel/Cultivation/CultivationViewModel.cs:330-353`），以及角色属性页 / 养成页「从米游社同步角色」（`Service/AvatarInfo/AvatarInfoService.cs:28-33`、`CultivationViewModel.cs:421-423`）。没有定时或自动刷新。

## 2. 我们的实现和胡桃的不同

| 项 | 胡桃 | 这里 |
|---|---|---|
| 开关 | 按钮，手动 | 独立命令 / 选项，默认不调用；执行前提示「会调用米游社养成计算器接口，可能触发人机验证」并确认，`--yes` 跳过 |
| 反推范围 | 全部角色满级满天赋 + 全部 4、5 星武器满级（多调 `avatar/list`、`weapon/list` 两个接口） | 只发**当前计划的条目**（只调一次 `batch_compute`）；覆盖的是计划用到的材料，足够算缺口 |
| 写入 | 整份替换该计划的背包 | 写进 UID 的已有材料表（所有计划共用）：缺的（lack_num > 0）精确覆盖，0 就删；够用的（lack_num = 0）只在原来记的比 num 少时提高到 num，原来更多的保留 |
| 请求头 | 胡桃 UA，无 x-rpc 头，无 DS | 和 `mihoyo.py` 战绩接口一致：`UA_PC`、`APP_VERSION`（`passport.py` 常量）、`x-rpc-client_type: 5`、`x-rpc-device_id`；同样**不签 DS**；有 `device_fp` 才带 |
| cookie | batch_compute：cookie_token + ltoken；其他：cookie_token | 都用 `passport.web_cookies` 换来的完整网页 cookie（cookie_token + ltoken） |
| 1034 | 不处理，只报错 | 走战绩接口的流程（`mihoyo.pass_challenge`：createVerification → 用户在浏览器完成极验 → verifyVerification），challenge 存 `challenge.json` 并复用，带 `x-rpc-challenge` 重试一次；仍 1034 就报错 |
| 等级 > 90 | 不涉及 | 请求按 90 截断（无主的命星本地另算） |
| 旅行者 | 跳过 | 跳过（要按元素给 `element_attr_id`，技能组 id 元数据里没有） |
| 对照校验 | 无 | 计算器返回的每个条目的消耗（`items[i]` 的 avatar / skill / weapon consume）和本地 `cultivation/calc.py` 的结果逐项对照，不一致就打印 |
| 突破状态 | 写进角色信息库 | `tc sync --ascension`：写进 `mihoyo.good.json` 的 `ascension`（Names.to_good 之前按中文名对应） |

设备指纹已按胡桃 `DeviceFpClient` / `UserFingerprintService` 接入：在线操作注册并每七天刷新，本地保存稳定设备参数，计算器、登录、战绩和人机验证请求共用设备 id / 指纹。首次失败不发送随机占位指纹，刷新失败保留旧值并提示，下次联网重试。仍由用户本人完成极验，不自动打码。

## 全部刷新（2026-11 起）

| 步骤 | 请求 | 写到哪 |
|---|---|---|
| 角色同步 | `character/list` 之后 `sync/avatar/list`（每页 20 个，35 个角色 2 个请求） | `mihoyo.good.json` 的 `ascension`；每个角色的来源写进 `mihoyo.extra.json`（`ascension_source`） |
| 已有材料 | `batch_compute` 一次：账号已有角色各 1→90、天赋 1→10，武器各 1→满级（三星以上），加上所有养成计划的条目；武器塞进角色项的 `weapon` 字段（同胡桃 `PromotionDeltaFactory`） | `cultivation.json` 的 `have`、`have_info`（来源、时间、是否只是下限）、`have_synced_at` |

和胡桃的不同：胡桃发的是游戏里全部角色和四、五星武器（多调 `avatar/list`、`weapon/list`），这里只发账号已有的（都是服务端认得的 id），
覆盖培养方案和养成计划会用到的材料；写入规则同 `have-sync`（精确的覆盖，「够用」只在原来记的更少时提高）。
旅行者的突破次数也写（胡桃跳过）：`sync/avatar/list` 的旅行者对上同步结果里的 `TravelerXxx`，突破次数和元素无关。
计算器失败（接口报错、challenge 不被接受、验证没完成）：角色同步照样成功，突破次数按等级推算，步骤说明里写原因；已有材料这一步记失败。

## 3. 不确定的地方（需要真实冒烟测试确认）

1. **不签 DS 是否可用**：胡桃和 genshin.py 都不签，应该可以；如果返回 `-10001` 等签名错误，再考虑补 DS。
2. **战绩接口的 challenge 对计算器是否有效**：`pass_challenge` 的 `x-rpc-challenge_path` 写的是战绩 `character/list`（在 `mihoyo.py` 里，本模块不改）。计算器如果真返回 1034，验证后重试仍可能失败——此时会报错提示。
3. **`from_user_sync: true` 的含义**：胡桃默认 true。如果服务端据此用账号的真实练度覆盖请求里的「当前等级」，对照校验时会出现与本地不一致（本地按计划里的当前值算）。
4. **武器突破状态发不过去**：卡在 20/40/…/80 且已突破的武器，计算器会多算一次突破，对照时会显示差异。
5. 计算器的摩拉按实际经验算，本地按整本经验书算（同胡桃离线计算器），摩拉差几千是预期的。
