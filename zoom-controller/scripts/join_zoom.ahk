#Requires AutoHotkey v2.0
; 引数: 1=MeetingID, 2=Password(任意), 3=DisplayName(任意)
meetingId := A_Args.Length >= 1 ? A_Args[1] : ""
pass     := A_Args.Length >= 2 ? A_Args[2] : ""
uname    := A_Args.Length >= 3 ? A_Args[3] : ""

if (meetingId = "")
{
    MsgBox("MEETING_ID が空です。")
    ExitApp(1)
}

url := "zoommtg://zoom.us/join?action=join&confno=" . meetingId
if (pass  != "") url .= "&pwd="   . pass
if (uname != "") url .= "&uname=" . uname  ; ※必要なら後で URI エンコード実装

Run(url)  ; Zoom のURLスキームで直接参加
ExitApp(0)
