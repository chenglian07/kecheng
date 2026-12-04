@echo off
set "IDF_PATH=D:\Espressif\Espressif\frameworks\esp-idf-v5.4.4"
call "D:\Espressif\Espressif\idf_cmd_init.bat" >nul 2>&1
cd /d "d:\shangke\zhou\week2\esp32_firmware"
echo [%date% %time%] Starting build... > d:\shangke\zhou\week2\esp32_firmware\build_output.log
idf.py %* >> d:\shangke\zhou\week2\esp32_firmware\build_output.log 2>&1
echo [%date% %time%] BUILD_EXIT_CODE=%errorlevel% >> d:\shangke\zhou\week2\esp32_firmware\build_output.log
echo BUILD_DONE >> d:\shangke\zhou\week2\esp32_firmware\build_output.log