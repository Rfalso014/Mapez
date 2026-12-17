@echo off
echo.
echo   Se borra lo que se registro en el MIG de PRUEBA (no toca Bot Web ni ningun MIG de verdad).
echo.
choice /c SN /m "  Borrar"
if errorlevel 2 exit /b
del /q "%~dp0datos\registrado_en_mig_de_prueba.json" 2>nul
echo   Listo.
pause
