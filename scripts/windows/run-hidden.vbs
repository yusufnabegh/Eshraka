' Runs update-eshraka.bat without opening a window and writes the result to update.log.
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName)))
cmd = "cmd /c """"" & root & "\update-eshraka.bat"" auto >> """ & root & "\update.log"" 2>&1"""
CreateObject("WScript.Shell").Run cmd, 0, True
