#Requires AutoHotkey v2.0
if WinExist("ahk_exe Zoom.exe") {
    WinActivate
    Sleep(200)
    Send("!q")
    Sleep(200)
    Send("{Enter}")
}
ExitApp(0)
