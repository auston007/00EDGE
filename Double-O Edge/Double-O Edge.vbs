' Double-O Edge: double-click to start the helper (or restart it). It runs in the background with no window.
' The first time, it also installs what it needs and sets itself to start when you sign in to Windows.
Option Explicit
Dim sh, fso, Q, here, app, local, venv, py, silent, startup, stub

Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Q = Chr(34)
here = fso.GetParentFolderName(WScript.ScriptFullName)
app = here & "\app"
local = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Double-O Edge"
venv = local & "\venv"
py = venv & "\Scripts\python.exe"
silent = (WScript.Arguments.Count > 0)

Function ReadAll(path)
  ReadAll = ""
  If fso.FileExists(path) Then
    Dim f
    Set f = fso.OpenTextFile(path, 1)
    If Not f.AtEndOfStream Then ReadAll = f.ReadAll
    f.Close
  End If
End Function

Function NeedsSetup()
  NeedsSetup = True
  If Not fso.FileExists(py) Then Exit Function
  If Not fso.FileExists(local & "\installed.txt") Then Exit Function
  If ReadAll(local & "\installed.txt") <> ReadAll(app & "\requirements.txt") Then Exit Function
  NeedsSetup = False
End Function

' 1. Stop any helper that is already running (this is what makes a second click a restart).
sh.Run "powershell -NoProfile -WindowStyle Hidden -Command " & Q & "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*Double-O Edge*bridge[.]py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" & Q, 0, True

' 2. First run (or after an update that needs more add-ons): install them in a window you can see.
If NeedsSetup() Then
  sh.Run "cmd /c " & Q & Q & app & "\setup.bat" & Q & Q, 1, True
  If NeedsSetup() Then
    MsgBox "Setup did not finish, so Double-O Edge was not started. Double-click Double-O Edge again to retry.", 48, "Double-O Edge"
    WScript.Quit
  End If
End If

' 3. Start the helper with no window. Anything it prints goes to helper.log.
If Not fso.FolderExists(local) Then fso.CreateFolder local
sh.CurrentDirectory = app
' Full path to bridge.py on purpose: if this folder is opened through a network path (\\PC\share), cmd drops its working
' folder to C:\Windows and a bare "bridge.py" is then not found.
sh.Run "cmd /c " & Q & Q & py & Q & " " & Q & app & "\bridge.py" & Q & " > " & Q & local & "\helper.log" & Q & " 2>&1" & Q, 0, False

' 4. Start it by itself when you sign in. It waits for this drive to be available first.
startup = sh.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Windows\Start Menu\Programs\Startup"
stub = startup & "\Double-O Edge.vbs"
Dim want
want = "' Starts Double-O Edge when you sign in. Delete this file to stop that." & vbCrLf & _
  "Dim fso, sh, i" & vbCrLf & _
  "Set fso = CreateObject(""Scripting.FileSystemObject"")" & vbCrLf & _
  "Set sh = CreateObject(""WScript.Shell"")" & vbCrLf & _
  "For i = 1 To 40" & vbCrLf & _
  "  If fso.FileExists(""" & WScript.ScriptFullName & """) Then" & vbCrLf & _
  "    sh.Run ""wscript.exe """"" & WScript.ScriptFullName & """"" auto"", 0, False" & vbCrLf & _
  "    WScript.Quit" & vbCrLf & _
  "  End If" & vbCrLf & _
  "  WScript.Sleep 3000" & vbCrLf & _
  "Next" & vbCrLf
If fso.FolderExists(startup) Then
  If ReadAll(stub) <> want Then
    Dim out
    Set out = fso.CreateTextFile(stub, True)
    out.Write want
    out.Close
  End If
End If

' 5. Browser edition: if open-browser.txt sits next to this file, show the panel in the browser on a manual start.
If Not silent And fso.FileExists(here & "\open-browser.txt") Then
  WScript.Sleep 4000
  sh.Run "http://127.0.0.1:8777/", 1, False
End If

' 6. First install: ask what to set up (Xeneon Edge, browser, Quartermaster, tablet). Run again any time from "Set up Double-O Edge.vbs".
If Not silent And Not fso.FileExists(here & "\setup-done.txt") And fso.FileExists(here & "\Set up Double-O Edge.vbs") Then
  fso.CreateTextFile(here & "\setup-done.txt", True).Close
  sh.Run "wscript.exe " & Q & here & "\Set up Double-O Edge.vbs" & Q & " first", 1, True
  WScript.Quit
End If

If Not silent Then sh.Popup "Double-O Edge is running in the background.", 3, "Double-O Edge", 64
