@echo off
setlocal
set "HOWIE_DIR=%~dp0"
powershell.exe -NoProfile -Command "$d=$env:HOWIE_DIR; $s=New-Object -ComObject WScript.Shell; $l=$s.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'HowieTV.lnk')); $exe=Join-Path $d 'dist\HowieTV.exe'; if(Test-Path $exe){$l.TargetPath=$exe}else{$l.TargetPath=Join-Path $d 'Start HowieTV.cmd'}; $l.WorkingDirectory=$d; $l.IconLocation=(Join-Path $d 'app\howietv.ico'); $l.Save()"
if errorlevel 1 (
  echo Could not create shortcut.
) else (
  echo Created HowieTV shortcut on your Desktop.
  echo Keep this extracted folder in place.
)
pause
