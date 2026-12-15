@echo off
chcp 65001 >nul
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
cd /d %~dp0
%PY% -m antiplagiat check "demo\demo_LR3.zip" -o report.html
start report.html
pause
