## 下载哪个

| 系统 | 文件 | 用法 |
|---|---|---|
| Windows 10 / 11（64 位） | `*-windows-x64-setup.exe`（推荐） | 双击安装，默认装给当前用户、不要管理员权限；装好后在开始菜单打开 TeyvatCopilot，在「设置 → 应用」里卸载 |
| Windows（免安装） | `*-windows-x64.zip` | 解压到任意文件夹，双击 `teyvat-copilot.exe`；命令行用同目录的 `tc.exe` |
| macOS，Apple 芯片（M1 及以后） | `*-macos-arm64.dmg` | 打开 dmg，把 TeyvatCopilot 拖进「应用程序」；要 macOS 14 或更新 |
| macOS，Intel | `*-macos-x86_64.dmg` | 同上 |
| Linux x64（试验，构建失败时没有） | `*-linux-x64.tar.gz` | 解压后运行 `teyvat-copilot`；没有 GTK / Qt WebView 时用系统浏览器 |

不用装 Python。每个包都自带背包截图识别（OCR）。不知道 Mac 是哪种芯片：左上角苹果菜单 →「关于本机」，「芯片」写 Apple M… 的选 arm64，「处理器」写 Intel 的选 x86_64。

## 第一次打开

程序没有代码签名，第一次打开会被系统拦一下，放行一次以后就不再提示：

- **Windows**：出现「Windows 已保护你的电脑」时点「更多信息」→「仍要运行」。浏览器提示「不常下载」时选「保留」；杀毒软件隔离了文件时到杀毒软件里恢复并信任。可以先用 `certutil -hashfile 文件名 SHA256` 对照下面的 SHA256。
- **macOS**：
  1. 在「应用程序」里**右键（或按住 Control 点按）TeyvatCopilot →「打开」→ 再点「打开」**；
  2. 没有「打开」按钮（macOS 15 及以后）：先双击一次被拦下，再到「**系统设置 → 隐私与安全性**」，页面下方「已阻止打开 TeyvatCopilot」旁点「**仍要打开**」，输入密码；
  3. 提示「已损坏，无法打开」时，在「终端」里运行下面这行，再双击打开：
     ```
     xattr -dr com.apple.quarantine /Applications/TeyvatCopilot.app
     ```

## 数据和升级

- 账号、凭证、缓存、日志都在用户目录，不在程序文件夹里：Windows `%APPDATA%\teyvat-copilot`，macOS `~/Library/Application Support/teyvat-copilot`。
- 升级：Windows 直接运行新版本的安装程序覆盖安装（免安装版换掉整个文件夹），macOS 把新版本拖进「应用程序」替换。数据不受影响。
- 卸载程序不会删数据；不再使用时可以手动删掉上面的数据目录。
