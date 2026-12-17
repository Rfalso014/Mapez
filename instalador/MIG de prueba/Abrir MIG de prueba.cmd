@echo off
rem MIG de PRUEBA (simulador): imita las pantallas de MIG para probar Bot Web en una PC sin MIG.
rem Usuario: prueba   Contrasena: prueba123   (son de prueba: no son de ningun MIG de verdad)
rem La primera vez se compila solo (programa\SimuladorMIG.cs) con el compilador de C# que trae Windows.
setlocal
cd /d "%~dp0"
if not exist "%~dp0datos" mkdir "%~dp0datos"
if not exist "%~dp0programa\SimuladorMIG.exe" (
    set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    if not exist "%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" set "CSC=%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
    call "%%CSC%%" /nologo /target:winexe /out:"%~dp0programa\SimuladorMIG.exe" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll "%~dp0programa\SimuladorMIG.cs" >"%~dp0datos\compilar.log" 2>&1
)
if not exist "%~dp0programa\SimuladorMIG.exe" (
    echo No se pudo preparar el MIG de prueba: mira datos\compilar.log
    pause
    exit /b 1
)
set "SIM_MIG_DB=%~dp0datos\registrado_en_mig_de_prueba.json"
set "SIM_MIG_SUPLIDORES=%~dp0programa\suplidores_prueba.txt"
set "SIM_MIG_INICIO=login"
set "SIM_MIG_USUARIO=prueba"
set "SIM_MIG_CLAVE=prueba123"
set "SIM_MIG_EMPRESAS=91   EMPRESA DEMO SRL|92   SERVICIOS DEMO DEL CARIBE SA"
start "" "%~dp0programa\SimuladorMIG.exe"
