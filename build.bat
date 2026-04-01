@echo off
title Сборка ChatModerator
chcp 65001 >nul
cd /d "%~dp0"

:: Цвета для красивого вывода
set "GREEN=[92m"
set "YELLOW=[93m"
set "RED=[91m"
set "CYAN=[96m"
set "WHITE=[97m"
set "RESET=[0m"

echo %CYAN%╔════════════════════════════════════════╗%RESET%
echo %CYAN%║     СБОРКА CHAT MODERATOR v2.0        ║%RESET%
echo %CYAN%╚════════════════════════════════════════╝%RESET%
echo.

:: Проверка наличия необходимых файлов
echo %CYAN%[1/5]%RESET% Проверка файлов проекта...

set "MISSING=0"
if not exist "GuardApp.py" (
    echo %RED%  ❌ GuardApp.py не найден!%RESET%
    set MISSING=1
) else (
    echo %GREEN%  ✅ GuardApp.py найден%RESET%
)

if not exist "ai\ai_service.py" (
    echo %RED%  ❌ ai\ai_service.py не найден!%RESET%
    set MISSING=1
) else (
    echo %GREEN%  ✅ ai\ai_service.py найден%RESET%
)

if not exist "ai\__init__.py" (
    echo Создаю __init__.py...
    echo # AI module > ai\__init__.py
    echo %GREEN%  ✅ ai\__init__.py создан%RESET%
)

if %MISSING%==1 (
    echo.
    echo %RED%Ошибка: Отсутствуют важные файлы!%RESET%
    pause
    exit /b 1
)

:: Проверка Python
echo.
echo %CYAN%[2/5]%RESET% Проверка Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo %RED%  ❌ Python не найден!%RESET%
    echo.
    echo %YELLOW%  Скачай Python с официального сайта:%RESET%
    echo %WHITE%  https://www.python.org/downloads/%RESET%
    echo.
    echo %YELLOW%  После установки Python запусти этот батник снова%RESET%
    pause
    exit /b 1
) else (
    for /f "tokens=*" %%i in ('python --version 2^>nul') do echo %GREEN%  ✅ %%i%RESET%
)

:: Обновление pip
echo.
echo %CYAN%[3/5]%RESET% Обновление pip...
python -m pip install --upgrade pip >nul 2>&1
echo %GREEN%  ✅ pip обновлен%RESET%

:: Установка PyInstaller
echo.
echo %CYAN%[4/5]%RESET% Установка PyInstaller...
python -m pip install pyinstaller >nul 2>&1
if errorlevel 1 (
    echo %RED%  ❌ Не удалось установить PyInstaller%RESET%
    echo.
    echo %YELLOW%Пробую установить снова с подробным выводом...%RESET%
    python -m pip install pyinstaller
    pause
    exit /b 1
) else (
    python -m pip show pyinstaller | findstr "Version" > tmp.txt
    set /p VERSION=<tmp.txt
    del tmp.txt
    echo %GREEN%  ✅ PyInstaller установлен%RESET%
)

:: Подготовка к сборке
echo.
echo %CYAN%[5/5]%RESET% Подготовка к сборке...

:: Удаляем старую сборку
if exist "dist" (
    echo %YELLOW%  ⚠ Удаление старой папки dist...%RESET%
    rmdir /s /q "dist" >nul 2>&1
)
if exist "build" (
    rmdir /s /q "build" >nul 2>&1
)
if exist "*.spec" (
    del /f /q *.spec >nul 2>&1
)

:: Сборка программы
echo.
echo %GREEN%Начинаю сборку программы (это может занять 1-2 минуты)...%RESET%
echo %YELLOW%Пожалуйста, подожди...%RESET%
echo.

python -m PyInstaller ^
 --noconfirm ^
 --clean ^
 --onedir ^
 --windowed ^
 --name "ChatModerator" ^
 --add-data "ai;ai" ^
 --add-data "data;data" ^
 GuardApp.py

:: Проверка результата
if errorlevel 1 (
    echo.
    echo %RED%╔════════════════════════════════════════╗%RESET%
    echo %RED%║        ОШИБКА ПРИ СБОРКЕ!             ║%RESET%
    echo %RED%╚════════════════════════════════════════╝%RESET%
    echo.
    echo %YELLOW%Возможные причины:%RESET%
    echo   - Ошибки в коде GuardApp.py
    echo   - Отсутствуют зависимости
    echo   - Проблемы с путями к файлам
    echo.
    pause
    exit /b 1
)

:: Копируем папки данных (дублируем для надежности)
echo.
echo %CYAN%Копирование файлов в готовую сборку...%RESET%

if exist "dist\ChatModerator" (
    :: Копируем папку data
    if exist "data" (
        if not exist "dist\ChatModerator\data" mkdir "dist\ChatModerator\data"
        xcopy /E /I /Y "data\*.*" "dist\ChatModerator\data\" >nul 2>&1
        echo %GREEN%  ✅ Папка data скопирована%RESET%
    )
    
    :: Копируем папку ai
    if exist "ai" (
        if not exist "dist\ChatModerator\ai" mkdir "dist\ChatModerator\ai"
        xcopy /E /I /Y "ai\*.*" "dist\ChatModerator\ai\" >nul 2>&1
        echo %GREEN%  ✅ Папка ai скопирована%RESET%
    )
)

:: Создаем README и лог-файлы
(
echo ====================================
echo    CHAT MODERATOR - ГОТОВАЯ ПРОГРАММА
echo ====================================
echo.
echo 📁 СОДЕРЖИМОЕ ПАПКИ:
echo    ChatModerator.exe  - программа (Python не нужен!)
echo    data\              - папка со словарями
echo    ai\                - папка с ИИ модулем
echo    _internal\         - системные файлы
echo.
echo 🚀 ЗАПУСК:
echo    1. Просто запусти ChatModerator.exe
echo    2. Ничего устанавливать не нужно!
echo.
echo 📝 РЕДАКТИРОВАНИЕ СЛОВАРЕЙ:
echo    data\mat_ru.txt        - русские маты
echo    data\mat_en.txt        - английские маты
echo    data\oskorbleniya.txt  - оскорбления
echo    data\suspicious.txt    - подозрительные слова
echo.
echo 📊 ЛОГИ:
echo    debug_log.txt - отладочная информация
echo.
echo ✅ ВСЕ ГОТОВО К РАБОТЕ!
) > "dist\ChatModerator\README.txt"

:: Создаем пустой debug лог
echo # Лог отладки ChatModerator > "dist\ChatModerator\debug_log.txt"
echo # Дата сборки: %date% %time% >> "dist\ChatModerator\debug_log.txt"
echo # ================================ >> "dist\ChatModerator\debug_log.txt"

:: Считаем размер папки
set "SIZE="
for /f "tokens=3" %%a in ('dir "dist\ChatModerator" /-c ^| findstr "файлов"') do set SIZE=%%a

echo.
echo %GREEN%╔════════════════════════════════════════╗%RESET%
echo %GREEN%║     СБОРКА УСПЕШНО ЗАВЕРШЕНА!         ║%RESET%
echo %GREEN%╚════════════════════════════════════════╝%RESET%
echo.
echo %WHITE%📁 Готовая программа:%RESET%
echo   %CYAN%dist\ChatModerator\%RESET%
echo.
echo %WHITE%📦 Размер папки: %SIZE%
echo.
echo %WHITE%Содержимое:%RESET%
dir "dist\ChatModerator" /b | findstr /v /i "_internal" | findstr /v /i ".dll" | findstr /v /i ".zip"
echo.
echo %GREEN%✨ Программа готова к использованию!%RESET%
echo %YELLOW%💡 Python НЕ НУЖЕН для запуска!%RESET%
echo.
echo %WHITE%Нажми любую клавишу чтобы открыть папку с программой...%RESET%
pause >nul

:: Открываем папку с результатом
start "" "dist\ChatModerator"