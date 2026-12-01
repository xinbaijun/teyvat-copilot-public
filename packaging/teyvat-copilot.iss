; Windows 安装程序（Inno Setup 6，docs/RELEASE.md §1、§7）。先跑完 PyInstaller，再在仓库根目录：
;   iscc /DAppVersion=0.1.0 /DNumVersion=0.1.0 /DSourceDir=<绝对路径>\dist\teyvat-copilot /O<输出目录> /F<文件名不含 .exe> packaging\teyvat-copilot.iss
; CI 里（.github/workflows/release.yml「安装程序（Windows）」）参数都由 workflow 给。
;
; - 默认装给当前用户（%LOCALAPPDATA%\Programs\TeyvatCopilot），不要管理员权限；向导里可以改成所有用户（Program Files，要 UAC）。
; - 程序不往安装目录写任何东西：数据、日志、实例锁都在 %APPDATA%\teyvat-copilot（src/teyvat_copilot/paths.py），
;   装进 Program Files 也能正常运行；卸载不删数据目录，重装或升级后数据还在。
; - 开始菜单快捷方式（双击用的 teyvat-copilot.exe），可选桌面快捷方式；命令行版 tc.exe 在安装目录里，不加进 PATH。
; - 升级：直接装新版本覆盖。先删掉旧的 _internal\（PyInstaller 的依赖目录，旧版本多出来的文件不留下）；
;   程序在运行时安装程序会提示先关闭（Restart Manager）。
; 这个文件要存成带 BOM 的 UTF-8（Inno Setup 6 靠 BOM 识别中文）。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
; 文件属性里的版本只能是数字（0.2.0-rc.1、0.1.0+abc1234 这种由 workflow 去掉后缀再传）
#ifndef NumVersion
  #define NumVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\teyvat-copilot"
#endif
#ifndef AppURL
  #define AppURL "https://github.com/xinbaijun/teyvat-copilot-public"
#endif

[Setup]
; AppId 固定不变：Windows 靠它认出是同一个程序（升级覆盖、卸载项）。改了会变成另一个程序
AppId={{23731461-C6A2-41F9-B287-492E1122A171}
AppName=TeyvatCopilot
AppVersion={#AppVersion}
AppVerName=TeyvatCopilot {#AppVersion}
AppPublisher=xinbaijun
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#NumVersion}
DefaultDirName={autopf}\TeyvatCopilot
DefaultGroupName=TeyvatCopilot
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\teyvat-copilot.exe
UninstallDisplayName=TeyvatCopilot
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
OutputDir=..\dist
OutputBaseFilename=TeyvatCopilot-{#AppVersion}-windows-x64-setup

[Languages]
; 官方安装包里有简体中文翻译时用中文界面，没有时用英文（下面自己写的文字都是中文）
#if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#else
Name: "en"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\TeyvatCopilot"; Filename: "{app}\teyvat-copilot.exe"; Comment: "原神抽卡和养成决策助手"
Name: "{autodesktop}\TeyvatCopilot"; Filename: "{app}\teyvat-copilot.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\teyvat-copilot.exe"; Description: "现在打开 TeyvatCopilot"; Flags: nowait postinstall skipifsilent
