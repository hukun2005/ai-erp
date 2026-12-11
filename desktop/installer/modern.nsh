; AI-ERP Windows 10 / 11 主版本安装包的系统检测
;
; 安装前检查：
;   1. 只支持 64 位系统
;   2. Windows 7 / 8 / 8.1 不允许安装（Electron 45 已不支持），引导使用兼容版
;   3. 已安装 Windows 7 兼容版时提示将替换为主版本（用户数据保留）
; 同运行环境的降级由应用内自动更新（allowDowngrade=false）拦截。
!include "LogicLib.nsh"
!include "x64.nsh"

; 不能用 CurrentVersion 判断 Windows 10/11：该值在 Windows 10/11 上仍是
; "6.3"，会把现代系统误判成 Windows 8.1。Windows 10/11 新增的
; CurrentMajorVersionNumber 才是可靠标记；Windows 7/8/8.1 没有这个值。

!macro customInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "AI-ERP 仅提供 64 位安装包，请在 64 位 Windows 10/11 上安装。"
    Abort
  ${EndIf}

  ReadRegDWORD $R0 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CurrentMajorVersionNumber"
  ReadRegStr $R1 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CurrentVersion"

  ${If} $R0 < 10
    ${If} $R1 == "6.1"
      MessageBox MB_OK|MB_ICONSTOP "检测到 Windows 7，主版本无法在这里运行。$\r$\n$\r$\n请安装 AI-ERP-Setup-Win7-x64.exe（功能一致，使用 Windows 7 兼容运行环境）。"
    ${Else}
      MessageBox MB_OK|MB_ICONSTOP "AI-ERP 主版本要求 Windows 10 或 Windows 11（64 位）。$\r$\n$\r$\nWindows 8/8.1 已不在支持范围内，请升级系统。"
    ${EndIf}
    Abort
  ${EndIf}

  ReadRegStr $R2 HKCU "Software\AI-ERP" "Flavor"
  ${If} $R2 == "win7"
    MessageBox MB_YESNO|MB_ICONINFORMATION "检测到已安装 AI-ERP Windows 7 兼容版。$\r$\n$\r$\n安装主版本会替换程序文件，用户数据（数据库、上传文件、日志）保持不变。是否继续？" IDYES +2
    Abort
  ${EndIf}
!macroend

!macro customInstall
  WriteRegStr HKCU "Software\AI-ERP" "Flavor" "modern"
  WriteRegStr HKCU "Software\AI-ERP" "Channel" "latest"
  WriteRegStr HKCU "Software\AI-ERP" "Version" "${VERSION}"
!macroend

!macro customUnInstall
  DetailPrint "用户数据目录（数据库、上传文件、日志）保留，不会被卸载程序删除。"
!macroend
