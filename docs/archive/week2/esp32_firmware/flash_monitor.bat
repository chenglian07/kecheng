@echo off
set "IDF_PATH=D:\Espressif\Espressif\frameworks\esp-idf-v5.4.4"
call "D:\Espressif\Espressif\idf_cmd_init.bat" >nul 2>&1
cd /d "d:\shangke\zhou\week2\esp32_firmware"
echo ============================================
echo   Flashing to COM4 and starting monitor...
echo   Press Ctrl+] to exit monitor
echo ============================================
idf.py -p COM4 flash monitor
