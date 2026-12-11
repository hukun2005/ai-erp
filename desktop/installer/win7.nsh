; AI-ERP Windows 7 兼容版安装包的系统检测
;
; 安装前检查：
;   1. 只支持 64 位系统（32 位 Windows 7 未验证，不提供安装包）
;   2. 只允许 Windows 7（6.1）安装，且提示需要 SP1
;   3. 已安装 Windows 10/11 主版本时禁止用兼容版覆盖
; 检测只做提示和拦截，不修改系统信息，也不读写用户业务数据。
!include "LogicLib.nsh"
!include "x64.nsh"

; Windows 10/11 也把 CurrentVersion 报成 6.3，因此先看只存在于 10+ 的
; CurrentMajorVersionNumber；不存在（0）时再用 CurrentVersion=6.1 与
; CSDVersion 判断 Windows 7 SP1。检测只做提示和拦截，不修改系统信息。

!macro customInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "AI-ERP Windows 7 兼容版仅提供 64 位安装包。$\r$\n$\r$\n当前系统为 32 位，请改用 64 位 Windows 7 SP1 或升级到 Windows 10/11。"
    Abort
  ${EndIf}

  ReadRegDWORD $R0 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CurrentMajorVersionNumber"
  ReadRegStr $R1 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CurrentVersion"
  ReadRegStr $R2 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CSDVersion"

  ${If} $R0 >= 10
    MessageBox MB_OK|MB_ICONSTOP "检测到 Windows 10/11。$\r$\n$\r$\n请安装 AI-ERP-Setup-Win10-11-x64.exe；Windows 7 兼容版不能覆盖主版本。"
    Abort
  ${EndIf}

  ${If} $R1 != "6.1"
    MessageBox MB_OK|MB_ICONSTOP "此安装包仅适用于 Windows 7 SP1（64 位）。$\r$\n$\r$\nWindows 8/8.1 不在支持范围内；Windows 10/11 请安装 AI-ERP-Setup-Win10-11-x64.exe。"
    Abort
  ${EndIf}

  ${If} $R2 == ""
    MessageBox MB_OK|MB_ICONSTOP "检测到 Windows 7 未安装 Service Pack 1。$\r$\n$\r$\nAI-ERP 需要 Windows 7 SP1 及相应根证书/TLS 补丁，请先安装 SP1 再运行安装程序。"
    Abort
  ${EndIf}

  ; 跨运行环境覆盖保护：兼容版不得覆盖 Windows 10/11 主版本
  ReadRegStr $R2 HKCU "Software\AI-ERP" "Flavor"
  ${If} $R2 == "modern"
    MessageBox MB_OK|MB_ICONSTOP "检测到当前电脑已安装 AI-ERP Windows 10/11 主版本。$\r$\n$\r$\n兼容版不允许覆盖主版本（会降低性能与安全性）。请直接使用已安装的主版本，或先卸载后再安装兼容版。"
    Abort
  ${EndIf}
!macroend

!macro customInstall
  WriteRegStr HKCU "Software\AI-ERP" "Flavor" "win7"
  WriteRegStr HKCU "Software\AI-ERP" "Channel" "win7"
  WriteRegStr HKCU "Software\AI-ERP" "Version" "${VERSION}"
!macroend

!macro customUnInstall
  DetailPrint "用户数据目录（数据库、上传文件、日志）保留，不会被卸载程序删除。"
!macroend
