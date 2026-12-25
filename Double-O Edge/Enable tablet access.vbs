' Turns on tablet access: the panel can then also be opened from a tablet, phone or another PC on your home network.
' It restarts the helper, lets Windows accept connections on port 8777 from your home network only, then shows
' the address to open and the pairing code to type once.
Option Explicit
Dim fso, sh, here, tfile, i, msg, f, ruleOn, shell, ex, out, fw, answer
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
tfile = here & "\app\.tmp\tablet.txt"

Function RuleExists()
  RuleExists = False
  On Error Resume Next
  Set ex = sh.Exec("cmd.exe /c netsh advfirewall firewall show rule name=""Double-O Edge tablet""")
  out = ex.StdOut.ReadAll
  If InStr(out, "Double-O Edge tablet") > 0 And InStr(out, "8777") > 0 Then RuleExists = True
  On Error GoTo 0
End Function

If fso.FileExists(tfile) Then fso.DeleteFile tfile, True
fso.CreateTextFile(here & "\lan-on.txt", True).Close
sh.Run "wscript.exe """ & here & "\Double-O Edge.vbs"" auto", 0, True
For i = 1 To 40
  If fso.FileExists(tfile) Then Exit For
  WScript.Sleep 1000
Next

' Windows blocks other devices by default, and the helper runs hidden so Windows never gets to ask.
' One allow rule for port 8777, only for computers on your own network, fixes that. It needs one "Yes" on the Windows prompt.
ruleOn = RuleExists()
If Not ruleOn Then
  answer = MsgBox("Windows needs to be told that devices on your home network may open Double-O Edge (port 8777, your own network only)." & vbCrLf & vbCrLf & _
    "Click OK, then click Yes on the Windows prompt that follows.", 65, "Double-O Edge - one-time step")
  If answer = 1 Then
    Set shell = CreateObject("Shell.Application")
    shell.ShellExecute "powershell.exe", "-NoProfile -ExecutionPolicy Bypass -Command ""Remove-NetFirewallRule -DisplayName 'Double-O Edge tablet' -ErrorAction SilentlyContinue; New-NetFirewallRule -DisplayName 'Double-O Edge tablet' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8777 -Profile Any -RemoteAddress LocalSubnet | Out-Null; & '" & here & "\app\open-port.ps1'; Start-Sleep -Seconds 6""", "", "runas", 1
    For i = 1 To 25
      WScript.Sleep 1000
      If RuleExists() Then Exit For
    Next
    ruleOn = RuleExists()
  End If
End If

If fso.FileExists(tfile) Then
  WScript.Sleep 500
  Set f = fso.OpenTextFile(tfile, 1)
  msg = f.ReadAll
  f.Close
  If ruleOn Then
    msg = msg & vbCrLf & "Windows firewall: OK (port 8777 is open to your home network only)."
  Else
    msg = msg & vbCrLf & "Windows firewall: NOT set. Other devices will not be able to connect. Run this again and click Yes on the Windows prompt."
  End If
  msg = msg & vbCrLf & "The tablet or PC must be on the same Wi-Fi/network as this PC (not a guest network)." & vbCrLf & _
    "If the address ever stops working, run this again: your PC's address can change. Run ""Disable tablet access"" to turn it off."
  MsgBox msg, 64, "Double-O Edge - tablet access is on"
Else
  MsgBox "Tablet access was switched on, but the helper did not report its address. Double-click Double-O Edge.vbs, then look in app\.tmp\tablet.txt", 48, "Double-O Edge"
End If
