' start serve.py hidden. ASCII only: no Chinese literals.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
startup = fso.GetParentFolderName(WScript.ScriptFullName)
ops     = fso.GetParentFolderName(startup)
repo    = fso.GetParentFolderName(ops)
pyw  = "C:\Users\zjx\AppData\Local\Programs\Python\Python311\pythonw.exe"
sh.CurrentDirectory = repo & "\src\front_end"
sh.Run """" & pyw & """ serve.py", 0, False
