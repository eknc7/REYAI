' REYAI Tek Tikla Masaustu Baslaticisi (Siyah CMD penceresi acmadan calistirir)
Option Explicit

Dim fso, shell, scriptDir, parentDir, pyExe, launcherPath, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
parentDir = fso.GetParentFolderName(scriptDir)
launcherPath = fso.BuildPath(scriptDir, "reyai_launcher.py")

' Proje ici .venv\Scripts\pythonw.exe onceliklidir (konsol penceresi kesinlikle acilmaz)
If fso.FileExists(fso.BuildPath(scriptDir, ".venv\Scripts\pythonw.exe")) Then
    pyExe = fso.BuildPath(scriptDir, ".venv\Scripts\pythonw.exe")
ElseIf fso.FileExists(fso.BuildPath(parentDir, ".venv\Scripts\pythonw.exe")) Then
    pyExe = fso.BuildPath(parentDir, ".venv\Scripts\pythonw.exe")
ElseIf fso.FileExists(fso.BuildPath(scriptDir, ".venv\Scripts\python.exe")) Then
    pyExe = fso.BuildPath(scriptDir, ".venv\Scripts\python.exe")
ElseIf fso.FileExists(fso.BuildPath(parentDir, ".venv\Scripts\python.exe")) Then
    pyExe = fso.BuildPath(parentDir, ".venv\Scripts\python.exe")
Else
    pyExe = "pythonw.exe"
End If

cmd = Chr(34) & pyExe & Chr(34) & " " & Chr(34) & launcherPath & Chr(34) & " --tray"
shell.CurrentDirectory = scriptDir
shell.Run cmd, 0, False
