' Lets tablets, phones and other computers on YOUR home network reach Double-O Edge (port 8777, your own network only).
' Windows blocks them by default, and the helper runs hidden so Windows never asks. Run this once if a tablet says
' "site can't be found" or "can't connect". It needs one Yes on the Windows prompt.
Option Explicit
Dim sh, ex, out, answer, shell, i, ok
Set sh = CreateObject("WScript.Shell")

Function RuleExists()
  RuleExists = False
  On Error Resume Next
  Set ex = sh.Exec("cmd.exe /c netsh advfirewall firewall show rule name=""Double-O Edge tablet""")
  out = ex.StdOut.ReadAll
  If InStr(out, "Double-O Edge tablet") > 0 And InStr(out, "8777") > 0 Then RuleExists = True
  On Error GoTo 0
End Function

If RuleExists() Then
  MsgBox "Already done: port 8777 is open to your home network only.", 64, "Double-O Edge"
Else
  answer = MsgBox("Click OK, then click Yes on the Windows prompt." & vbCrLf & "This opens port 8777 to devices on your own home network only.", 65, "Double-O Edge - one-time step")
  If answer = 1 Then
    Set shell = CreateObject("Shell.Application")
    shell.ShellExecute "cmd.exe", "/c netsh advfirewall firewall delete rule name=""Double-O Edge tablet"" >nul 2>&1 & netsh advfirewall firewall add rule name=""Double-O Edge tablet"" dir=in action=allow protocol=TCP localport=8777 profile=any remoteip=localsubnet", "", "runas", 0
    For i = 1 To 20
      WScript.Sleep 1000
      If RuleExists() Then Exit For
    Next
    If RuleExists() Then
      MsgBox "Done. Other devices on your home network can now open the address from ""Enable tablet access"".", 64, "Double-O Edge"
    Else
      MsgBox "The rule was not added (the Windows prompt may have been declined). Run this again and click Yes.", 48, "Double-O Edge"
    End If
  End If
End If
