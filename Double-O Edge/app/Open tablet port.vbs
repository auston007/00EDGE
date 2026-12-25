' Lets tablets, phones and other computers on YOUR home network reach Double-O Edge (port 8777, your own network only).
' Run this if a tablet or phone says "site can't be found", spins, or times out. It needs one Yes on the Windows prompt.
' It adds the allow rule AND removes any Windows "Block" rule for Python (a Block rule beats every allow rule).
Option Explicit
Dim sh, fso, here, answer, shell, ex, out, i, ok
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)

Function RuleExists()
  RuleExists = False
  On Error Resume Next
  Set ex = sh.Exec("cmd.exe /c netsh advfirewall firewall show rule name=""Double-O Edge tablet""")
  out = ex.StdOut.ReadAll
  If InStr(out, "Double-O Edge tablet") > 0 And InStr(out, "8777") > 0 Then RuleExists = True
  On Error GoTo 0
End Function

answer = MsgBox("Click OK, then click Yes on the Windows prompt." & vbCrLf & "This opens port 8777 to devices on your own home network only.", 65, "Double-O Edge - one-time step")
If answer = 1 Then
  Set shell = CreateObject("Shell.Application")
  shell.ShellExecute "powershell.exe", "-NoProfile -ExecutionPolicy Bypass -Command ""Remove-NetFirewallRule -DisplayName 'Double-O Edge tablet' -ErrorAction SilentlyContinue; New-NetFirewallRule -DisplayName 'Double-O Edge tablet' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8777 -Profile Any -RemoteAddress LocalSubnet | Out-Null; & '" & here & "\open-port.ps1'; Start-Sleep -Seconds 6""", "", "runas", 1
  For i = 1 To 25
    WScript.Sleep 1000
    If RuleExists() Then Exit For
  Next
  WScript.Sleep 3000
  If RuleExists() Then
    MsgBox "Done. Other devices on your home network can now open the address from the panel's TABLET box.", 64, "Double-O Edge"
  Else
    MsgBox "The rule was not added (the Windows prompt may have been declined). Run this again and click Yes.", 48, "Double-O Edge"
  End If
End If
