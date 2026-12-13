' Set up Double-O Edge. It runs by itself the first time you install, and you can run it again any time
' (double-click it) to set up the Xeneon Edge widget, the browser page, Quartermaster or tablet access.
' Answer No to anything you do not want now.
Option Explicit
Dim sh, fso, here, pairf, code, i, first, ttl, a, desk, lnk, f, msg, q, qm
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
q = Chr(34)
ttl = "Double-O Edge setup"
here = fso.GetParentFolderName(WScript.ScriptFullName)
first = (WScript.Arguments.Count > 0)
qm = here & "\Quartermaster"

If first Then
  a = MsgBox("Double-O Edge is installed and running." & vbCrLf & vbCrLf & _
    "A few quick questions will set up the parts you want. Answer No to anything you do not need now." & vbCrLf & _
    "You can do any of it later: just double-click ""Set up Double-O Edge"" in this folder again.", 65, ttl)
  If a = 2 Then
    MsgBox "No problem. Restart your PC before you start Star Citizen." & vbCrLf & _
      "To finish setting up later, double-click ""Set up Double-O Edge"" in the Double-O Edge folder.", 64, ttl
    WScript.Quit
  End If
End If

' The pairing code is made the first time the helper starts. Wait for it.
pairf = here & "\app\pair.txt"
For i = 1 To 60
  If fso.FileExists(pairf) Then Exit For
  WScript.Sleep 1000
Next
code = ""
If fso.FileExists(pairf) Then
  Set f = fso.OpenTextFile(pairf, 1)
  If Not f.AtEndOfStream Then code = Trim(f.ReadAll)
  f.Close
End If
If code <> "" Then sh.Run "cmd /c <nul set /p=" & code & "|clip", 0, True

' 1. Xeneon Edge
a = MsgBox("Will you use it on a Corsair Xeneon Edge screen?" & vbCrLf & vbCrLf & _
  "Yes opens the widget so iCUE imports it." & vbCrLf & "Already set up? Click No.", 36, ttl)
If a = 6 Then
  sh.Run q & here & "\double-o-edge.icuewidget" & q, 1, False
  If code <> "" Then
    msg = "iCUE should open and import the widget. Add it to your Edge screen, then open the widget's settings and paste your pairing code into the ""Pairing code"" box." & vbCrLf & vbCrLf & _
      "Your pairing code is:  " & code & vbCrLf & "It is already copied, so just press Ctrl+V." & vbCrLf & vbCrLf & _
      "(It is also saved in app\pair.txt.)"
  Else
    msg = "iCUE should open and import the widget. Your pairing code is not ready yet. Double-click ""Double-O Edge"", wait 20 seconds, then open app\pair.txt for the code and paste it into the widget's ""Pairing code"" setting."
  End If
  MsgBox msg, 64, ttl
End If

' 2. Browser
a = MsgBox("Will you use it in a web browser (a second monitor, for example)?" & vbCrLf & vbCrLf & _
  "Yes opens it now and puts a shortcut on your Desktop." & vbCrLf & "Already using it? Click No.", 36, ttl)
If a = 6 Then
  desk = sh.SpecialFolders("Desktop")
  On Error Resume Next
  Set lnk = sh.CreateShortcut(desk & "\Double-O Edge.url")
  lnk.TargetPath = "http://127.0.0.1:8777/"
  lnk.Save
  On Error GoTo 0
  sh.Run "http://127.0.0.1:8777/", 1, False
  MsgBox "Opened in your browser. No pairing code is needed." & vbCrLf & _
    "Double-click the empty background for full screen." & vbCrLf & _
    "You can open it again from the Desktop shortcut, or the ""Double-O Edge (browser)"" file in this folder.", 64, ttl
End If

' 3. Quartermaster
a = MsgBox("Will you use Quartermaster (your fleet and shopping lists)?" & vbCrLf & vbCrLf & _
  "Yes opens it in your browser." & vbCrLf & "Already using it? Click No.", 36, ttl)
If a = 6 Then
  sh.Run q & qm & "\quartermaster.html" & q, 1, False
  MsgBox "Quartermaster is open. To show your lists on the panel:" & vbCrLf & vbCrLf & _
    "1. In Quartermaster open Hub, then Turn on live Edge sync." & vbCrLf & _
    "2. When the save box opens, go to this folder:" & vbCrLf & "    " & qm & vbCrLf & _
    "    and save the file as  edge-data.js  (keep that name)." & vbCrLf & _
    "3. Leave the Quartermaster tab open. Then tap QUARTERMASTER on the panel." & vbCrLf & vbCrLf & _
    "You can do this later too: open Quartermaster\quartermaster.html.", 64, ttl
End If

' 4. Tablet
a = MsgBox("Will you use it on a tablet or phone on your home Wi-Fi?" & vbCrLf & vbCrLf & _
  "Yes turns on tablet access and shows the address to open." & vbCrLf & "Already turned on? Click No.", 36, ttl)
If a = 6 Then
  sh.Run "wscript.exe " & q & here & "\Enable tablet access.vbs" & q, 1, True
End If

' Done
msg = "All set."
If first Then msg = msg & vbCrLf & vbCrLf & "IMPORTANT: restart your PC (or sign out and back in) before you start Star Citizen. The game only sees the telemetry setting if it starts after it is set."
msg = msg & vbCrLf & vbCrLf & "Found a bug or have an idea? Double-click ""Send feedback"" in this folder."
msg = msg & vbCrLf & vbCrLf & "To set up more later, double-click ""Set up Double-O Edge"" in the Double-O Edge folder. When a new version is out, a green UPDATE NOW box appears on the panel."
MsgBox msg, 64, ttl
