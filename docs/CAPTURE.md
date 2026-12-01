# 抓包导入背包（`tc inventory capture`）

2026-11-09。用户要求在 OCR 之外加一条不靠截图的导入路径：登录游戏时服务器会一次性下发「全部物品」「全部角色」两条通知，
截下来解密就能得到和 GOOD v3 一样完整的数据（含副词条每一次的档位、待激活词条、星辉、祝圣），不用逐件点开背包。

这改变了项目原来「不抓包」的原则（docs/OCR_RESEARCH.md 开头、docs/REQUIREMENTS.md 第 4 节），所以默认关闭：
要显式运行子命令、确认风险说明，解密密钥要用户自己提供。

## 1. 风险

- 解密游戏通信违反《原神》用户协议里关于第三方工具、逆向的条款，比截图 OCR 和模拟键鼠更深一层。
  Irminsul、GGScanner 等导出工具都这么做，目前没有公开的封号案例，但官方没有背书，风险由用户承担。
- 只是**旁听**：不改游戏文件、不注入、不读写游戏内存、不向服务器发任何东西；本机只运行系统自带的 pktmon。
- 抓包文件里有登录请求（含账号令牌）。`tc` 解析完默认删除 .etl 和 .pcapng；`--keep-capture` 保留时不要分享。
- 解密密钥是从游戏客户端提取的材料，**不随项目分发**（见第 3 节）。

## 2. 使用步骤（Windows，需要管理员权限）

1. 准备密钥（第 3 节），放进数据目录的 `capture_keys/`（源码运行时是 `data/capture_keys/`，已在 .gitignore），或者用 `--keys` 指定；
2. **完全退出游戏**（必须从登录开始抓：会话密钥只在登录握手里出现）；
3. 在「以管理员身份运行」的终端里：
   ```
   uv run tc inventory capture                 # 显示风险说明，输入 y 后开始抓包
   uv run tc inventory capture --duration 120  # 或者 120 秒后自动结束，不用按回车
   ```
4. 看到「pktmon 已开始抓包」后启动游戏、点「进入游戏」，等进入大世界；
5. 回到终端按回车。`tc` 停止抓包 → 转换 → 解密 → 认出物品和角色通知 → 写 `inventory.capture.good.json` →
   和 OCR / GOOD 导入一样存成这个 UID 的扫描结果（`inventory.good.json`），有米游社同步数据时自动合并。

其他用法：
```
uv run tc inventory capture --pcap D:\login.pcapng       # 解析已有的抓包文件（pktmon etl2pcap、Wireshark 抓的都行）
uv run tc inventory capture --payloads D:\debug_capture  # 已解密的消息文件（GGScanner 的 debug_capture/*.bin 格式）
uv run tc inventory capture --dump D:\tc-cmds            # 另外把每条解密后的消息存下来，排查协议变化用
uv run tc inventory capture --min-artifact-rarity 5 --min-weapon-rarity 4
```
默认只导出三星及以上的武器、四星及以上的圣遗物（和 GGScanner 一样）。

没导出数据时会给一句诊断：没有 UDP 包（游戏不在本机、抓包开始太晚）→ 有流量但解不开（分发密钥过期）→
没抓到登录握手（没有完全退出游戏）→ 找不到会话密钥 → 解开了但没收到通知（没等进大世界，或协议变了）。

pktmon 的筛选器是全局的：如果你自己已经在 pktmon 里加了筛选器，或者另有 pktmon 抓包在运行，`tc` 会停下来提示，
不会动你的设置；它只会删掉自己加的筛选器、停掉自己开的抓包，不会结束任何进程。

## 3. 密钥

| 文件 | 作用 | 哪里有 |
|---|---|---|
| `gi.json` | 分发密钥表 `{版本号: 4096 字节 base64}`，解登录前的几条消息 | GGScanner 的 `genshin/keys/gi.json`（它的 docs/CAPTURE_KEY_CHECKS.md 说和 StarDB Exporter 的公开表同步） |
| `private_key_*.pem` | 客户端 RSA 私钥（PKCS#1），解登录响应里的服务端种子 | auto-artifactarium 的 `keys/private_key_4.pem`、`private_key_5.pem`（仓库 MIT） |

不放进仓库的理由：它们不是代码，是从游戏客户端提取的密钥材料；auto-artifactarium 的 MIT 许可证在法律上允许转载，
但随一个公开仓库分发游戏的私钥在服务条款上风险更大；gi.json 在 GGScanner（GPL-2.0-or-later）仓库里，上游 StarDB Exporter 的许可证未核实。
游戏大版本更新换分发密钥时，从上游拿新的 gi.json 覆盖即可。

## 4. 实现（`src/teyvat_copilot/inventory/capture/`）

净室做法同 OCR_RESEARCH.md 第 5 节：读 GGScanner 的 `genshin/src/capture/`（GPL-2.0-or-later）和 auto-artifactarium（MIT）的源码，
理解协议和启发式后用 Python 重写；变量名、函数结构、注释都是自己的，没有逐行翻译。协议本身（KCP、XOR、MT19937-64、
.NET Random、protobuf 线格式）是公开算法或公开规范，按参考实现 / 规范写。

| 模块 | 做什么 |
|---|---|
| `pktmon.py` | `pktmon filter add`（UDP 22101、22102 各一个，pktmon 一个筛选器写两个端口是「同时包含」）→ `pktmon start --capture --pkt-size 0`（默认只截 128 字节）→ 等待 → `stop` → `etl2pcap` → `filter remove` |
| `pcap.py` | 纯 Python 读 pcapng / pcap，以太网（含 VLAN）、裸 IP、loopback、Linux cooked；IPv4 / IPv6 上的 UDP |
| `kcp.py` | 这个游戏的 KCP 段是 32 字节头（标准 24 字节 + conv 后的 4 字节令牌 + 头后 4 字节）；旁路重组只收 PUSH 段，按 sn 去重排序、按 frg 拼装，不需要完整状态机。pktmon 同一个包会在多个网络组件上各记一次，按 sn 去重正好消掉 |
| `crypto.py` | XOR；分发密钥按「密文前两字节 ^ 0x4567」查版本；RSA（项目已有的 `rsa` 依赖）解 8 字节服务端种子；客户端种子 = .NET `Random(登录响应 sent_ms ± 1500 毫秒)` 的前 5 个 `NextDouble × 2^64`；会话密钥 = MT19937-64 两层派生后的 512 个输出。筛种子时只算密钥前 8 字节（MT 状态只初始化到 157 项、不做整轮 twist），纯 Python 最坏 3000×5 个候选也只要几秒 |
| `sniffer.py` | 连接控制包（≤20 字节，0xFF 是新握手 → 清状态）、两个方向各一个重组器、选密钥、解消息头 `0x4567 | cmd | head_len | data_len | head | body | 0x89AB` |
| `proto.py` | 最小 protobuf 解码（varint / fixed / 长度字段 / group），按内置 schema 解 Item、AvatarInfo 等；字段号认识但线类型不对时当未知字段（和 rust-protobuf 一样），嵌套消息坏了整条失败 |
| `match.py` | 不看命令号、不看外层字段号：外层每个 repeated 长度字段分组试解，最多且超过下限的那组就是列表。物品 ≥10 条且其中武器 / 圣遗物 ≥5；角色 ≥4 个且 ≥2 个有属性表；有前缀包裹时逐字节扫描「长度字段里的带装备 Item」。阈值同 GGScanner |
| `export.py` | 用胡桃元数据（Snap.Metadata，MIT）把 id 换成中文名，再走 `Names.to_good`（和 Enka 导入同一条路）：Avatar / Weapon / Reliquary / ReliquarySet / ReliquaryMainAffix / ReliquarySubAffix。属性表 4001 等级、1002 突破，`avatar_type == 1` 才是正式角色，天赋按 SkillDepot 的技能 id（旅行者按 enka.py 的规则），装备 guid → 装备者。副词条逐次累加，百分比 ×100 保留一位、固定值取整，都是半数进位 |

没有新增依赖：解密只用到项目已有的 `rsa`，其余纯标准库，所以不需要像 `ocr` 那样单列可选依赖。
没有实现 GGScanner 的成就识别（项目的 Inventory 没有成就字段）。

几个容易误判的地方（2026-11 实抓核对过）：
- 奇偶按 avatar_id 分男女（10000117 男性版 Manekin、10000118 女性版 Manekina），元素看 skill_depot_id 末两位（和旅行者编号不同）；
- 旅行者的命座只是**当前元素**的：换到还没解锁命座的元素时 talent_id_list 为空，导出 0 是对的（GOOD 只有一个旅行者）；
- 一星、二星武器（初始的无锋剑、猎弓等）默认不导出（`--min-weapon-rarity`）；OCR 扫描有时把它们认成名字相近的高星武器（猎弓 → 西风猎弓）；
- 10000134 这类 avatar_type 1 但没有技能、不能装备的「角色」不是可上场的角色，跳过。

## 5. 验证情况

- **已测（离线，tests/test_inventory_capture.py）**：protobuf 解码和畸形输入；结构匹配（任意外层字段号、只有材料、数量不足、
  角色通知不当物品、带前缀的包裹）；MT19937-64 参考向量、.NET Random(0) 参考值、密钥前 8 字节捷径；KCP 乱序 / 重复 / 分片；
  **合成的一次完整登录**（随机分发密钥、现生成的 RSA 密钥、偏 3 毫秒的客户端种子），写成 pcapng（含 VLAN、重复帧）和经典 pcap，
  从 UDP 一路解到 GOOD；转 GOOD 的数值和装备者；pktmon 调用顺序、中断清理、不动已有设置；CLI。
- **真实样本**：GGScanner 仓库 testdata 里的三条真实解密消息（items.bin 5806 件物品、avatars.bin 124 个角色、noise.bin）
  在本机存在时自动跑（GPL 项目里的数据，不拷进仓库；用 `TC_GGSCANNER_TESTDATA` 指定位置）。用真实元数据转出来是
  113 个角色、558 把三星以上武器、2273 件四星以上圣遗物，没有缺映射的 id（奇偶除外）。
- **未验证**：真实的实时抓包。需要管理员权限、退出并重新登录游戏，开发时做不了。具体没验证的是：pktmon 在本机的输出格式
  （空筛选器列表的行数、etl2pcap 的链路类型）、32 字节 KCP 头和会话密钥搜索在当前版本的真实流量上是否成立、
  分发密钥是否是当前版本的。第一次实跑请加 `--keep-capture --dump <目录>`，出问题时把诊断行和 dump 的文件名发回来。
