@echo off
chcp 65001 >nul
title Антиплагиат
cd /d "%~dp0"

echo ============================================
echo   Антиплагиат: запуск
echo ============================================

if not exist "antiplagiat\__main__.py" (
  echo [ОШИБКА] Файлы программы не найдены рядом с этим .bat.
  echo Сначала распакуйте архив целиком: правой кнопкой по ZIP, "Извлечь все",
  echo и запускайте ZAPUSK.bat из распакованной папки.
  goto :fail
)

set "PY="
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set PY="%VIRTUAL_ENV%\Scripts\python.exe"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [ОШИБКА] Python не найден. Установите Python 3.10+ с python.org,
  echo при установке отметьте "Add python.exe to PATH".
  goto :fail
)
%PY% -c "import sys; assert sys.version_info >= (3,10)" 2>nul
if errorlevel 1 (
  echo [ОШИБКА] Нужен Python 3.10 или новее. Сейчас:
  %PY% --version
  goto :fail
)
echo Python: & %PY% --version

echo.
echo [1/2] Установка библиотек (в первый раз 1-2 минуты)...
%PY% -m pip install --disable-pip-version-check -q -r requirements.txt > install_log.txt 2>&1
if errorlevel 1 (
  echo [ОШИБКА] Не удалось установить основные библиотеки. Подробности в install_log.txt
  type install_log.txt
  goto :fail
)
echo.
echo [2/2] Запуск. Адрес приложения появится ниже.
echo Не закрывайте это окно, пока идёт демонстрация.
echo.
%PY% -m antiplagiat serve %*
echo.
echo Программа остановилась. Если выше есть ошибка, пришлите её текст.
goto :end

:fail
echo.
echo Запуск не удался, см. сообщение выше.
:end
echo.
pause
