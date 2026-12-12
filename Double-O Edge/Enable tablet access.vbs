' Turns on tablet access: the panel can then also be opened from a tablet or phone on your home network.
' It restarts the helper, then shows the address to open and the pairing code to type once.
Option Explicit
Dim fso, sh, here, tfile, i, msg, f
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
tfile = here & "\app\.tmp\tablet.txt"
If fso.FileExists(tfile) Then fso.DeleteFile tfile, True
fso.CreateTextFile(here & "\lan-on.txt", True).Close
sh.Run "wscript.exe """ & here & "\Double-O Edge.vbs"" auto", 0, True
For i = 1 To 40
  If fso.FileExists(tfile) Then Exit For
  WScript.Sleep 1000
Next
If fso.FileExists(tfile) Then
  WScript.Sleep 500
  Set f = fso.OpenTextFile(tfile, 1)
  msg = f.ReadAll
  f.Close
  msg = msg & vbCrLf & "If Windows asks about the firewall, tick Private networks and click Allow." & vbCrLf & _
    "The tablet must be on the same Wi-Fi as this PC. Run ""Disable tablet access"" to turn this off."
  MsgBox msg, 64, "Double-O Edge - tablet access is on"
Else
  MsgBox "Tablet access was switched on, but the helper did not report its address. Double-click Double-O Edge.vbs, then look in app\.tmp\tablet.txt", 48, "Double-O Edge"
End If
