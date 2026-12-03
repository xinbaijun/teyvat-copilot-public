## 下载哪个

| 系统 | 文件 | 用法 |
|---|---|---|
| Windows 10 / 11（64 位） | `*-windows-x64-setup.exe`（推荐） | 双击安装，默认装给当前用户，不用管理员权限；开始菜单里打开 TeyvatCopilot，「设置 → 应用」里卸载 |
| Windows 免安装 | `*-windows-x64.zip` | 解压到随便哪个文件夹，双击 `teyvat-copilot.exe`；命令行用同目录的 `tc.exe` |
| macOS，Apple 芯片（M1 及以后） | `*-macos-arm64.dmg` | 打开 dmg，把 TeyvatCopilot 拖进「应用程序」；要 macOS 14 或更新 |
| macOS，Intel | `*-macos-x86_64.dmg` | 同上 |
| Linux x64（试验，构建失败时没有） | `*-linux-x64.tar.gz` | 解压后运行 `teyvat-copilot`；没有 GTK / Qt WebView 就用系统浏览器 |

不用装 Python，每个包都带背包截图识别（OCR）。不知道自己的 Mac 是哪种芯片：左上角苹果菜单 →「关于本机」，写着「芯片 Apple M…」的选 arm64，写着「处理器 Intel」的选 x86_64。

## 第一次打开

程序没做代码签名，第一次打开会被系统拦，放行一次之后就不再问了。

Windows 弹出「Windows 已保护你的电脑」时，点「更多信息」→「仍要运行」。浏览器说「不常下载」就选「保留」；杀毒软件把文件隔离了，就去杀毒软件里恢复并信任。不放心可以先用 `certutil -hashfile 文件名 SHA256` 对一下下面的 SHA256。

macOS 在「应用程序」里右键（或按住 Control 点）TeyvatCopilot →「打开」→ 再点「打开」。macOS 15 以后可能没有「打开」按钮，那就先双击一次让它拦下，再去「系统设置 → 隐私与安全性」，在页面下方「已阻止打开 TeyvatCopilot」旁边点「仍要打开」，输密码。提示「已损坏，无法打开」的话，在「终端」里跑下面这行再双击：

```
xattr -dr com.apple.quarantine /Applications/TeyvatCopilot.app
```

## 数据和升级

账号、凭证、缓存、日志都在用户目录，不在程序文件夹里：Windows `%APPDATA%\teyvat-copilot`，macOS `~/Library/Application Support/teyvat-copilot`。
升级时 Windows 直接运行新版安装程序覆盖（免安装版就整个文件夹换掉），macOS 把新版拖进「应用程序」替换，数据都不受影响。卸载不会删数据，不用了可以自己删掉上面那个目录。
