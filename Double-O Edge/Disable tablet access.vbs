' Turns tablet access off again (the panel then only opens on this PC).
Option Explicit
Dim fso, sh, here
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FileExists(here & "\lan-on.txt") Then fso.DeleteFile here & "\lan-on.txt", True
sh.Run "wscript.exe """ & here & "\Double-O Edge.vbs"" auto", 0, True
MsgBox "Tablet access is off.", 64, "Double-O Edge"
