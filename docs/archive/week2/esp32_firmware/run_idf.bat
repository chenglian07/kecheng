@echo off
set "IDF_PATH=D:\Espressif\Espressif\frameworks\esp-idf-v5.4.4"
call "D:\Espressif\Espressif\idf_cmd_init.bat"
if %errorlevel% neq 0 (
    echo ERROR: idf_cmd_init.bat failed
    exit /b 1
)
cd /d "d:\shangke\zhou\week2\esp32_firmware"
echo.
echo === Running: idf.py %* ===
echo.
idf.py %*
