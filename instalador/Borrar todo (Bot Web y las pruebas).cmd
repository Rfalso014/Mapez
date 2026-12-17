<# : Borrar Bot Web y las pruebas de esta PC, para instalar desde cero.  Doble clic.
@echo off
setlocal
chcp 65001 >nul
title Borrar todo antes de instalar
set "BORRAR_SCRIPT=%~f0"
set "BORRAR_DIR=%~dp0"
set "BORRAR_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "BORRAR_PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
cd /d "%TEMP%"
"%BORRAR_PS%" -NoProfile -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($env:BORRAR_SCRIPT, [Text.Encoding]::UTF8)))"
set "BORRAR_CODIGO=%errorlevel%"
endlocal & exit /b %BORRAR_CODIGO%
#>

# ============================================================================================================
#  Deja la PC sin Bot Web ni las pruebas, para volver a instalar desde cero:
#    - Bot Web entero (programa, datos, reportes, flujos, descargas, historial y ajustes de Facturas, contraseñas
#      guardadas del bot, accesos directos y tareas programadas), con el desinstalador oficial («Desinstalar Bot Web.cmd»).
#    - Las carpetas del «MIG de prueba» (Escritorio, Descargas y Documentos), con lo registrado en él.
#  Antes guarda un respaldo de los datos de Bot Web en el Escritorio.
#  NO toca: las fotos de las facturas, Python, el MIG de verdad.
#
#  Variables de prueba (ocultas):
#    BOTWEB_DESTINO=C:\carpeta   la carpeta de Bot Web (en vez de %USERPROFILE%\BotWeb)
#    BORRAR_SIN_PREGUNTAR=1      no pide escribir BORRAR ni espera Intro al final
#    BORRAR_RESPALDO_EN=C:\…     dónde dejar el respaldo (en vez del Escritorio)
#    BORRAR_BUSCAR_EN=C:\…       dónde buscar el MIG de prueba (en vez de Escritorio, Descargas y Documentos)
#    (y las del desinstalador: BOTWEB_SERVICIO, BOTWEB_SIN_ACCESOS, BOTWEB_SIN_TAREAS)
# ============================================================================================================

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
if ($env:BOTWEB_DESTINO) { $Base = [IO.Path]::GetFullPath($env:BOTWEB_DESTINO) } else { $Base = Join-Path $env:USERPROFILE 'BotWeb' }
$App = Join-Path $Base 'app'
$SinPreguntar = ($env:BORRAR_SIN_PREGUNTAR -eq '1')
$Desinstalador = Join-Path $env:BORRAR_DIR 'Desinstalar Bot Web.cmd'
$Escritorio = [Environment]::GetFolderPath('Desktop')

function Info([string]$t) { Write-Host "      $t" }
function Aviso([string]$t) { Write-Host "      $t" -ForegroundColor Yellow }
function Pausa { if (-not $SinPreguntar) { Write-Host ''; [void](Read-Host 'Pulsa Intro para cerrar esta ventana') } }

function Buscar-MigDePrueba {
    # Carpetas del kit «MIG de prueba»: tienen «Abrir MIG de prueba.cmd» y programa\SimuladorMIG (.exe o .cs).
    if ($env:BORRAR_BUSCAR_EN) { $raices = @($env:BORRAR_BUSCAR_EN) }
    else { $raices = @($Escritorio, (Join-Path $env:USERPROFILE 'Downloads'), [Environment]::GetFolderPath('MyDocuments')) }
    $kits = @()
    foreach ($r in ($raices | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique)) {
        foreach ($f in @(Get-ChildItem -LiteralPath $r -Recurse -Depth 4 -Filter 'Abrir MIG de prueba.cmd' -File -ErrorAction SilentlyContinue)) {
            if ((Test-Path -LiteralPath (Join-Path $f.DirectoryName 'programa\SimuladorMIG.exe')) -or (Test-Path -LiteralPath (Join-Path $f.DirectoryName 'programa\SimuladorMIG.cs'))) { $kits += $f.DirectoryName }
        }
    }
    return @($kits | Select-Object -Unique)
}

function Procesos-En([string]$carpeta) {
    $c = $carpeta.ToLower().TrimEnd('\') + '\'
    try {
        return @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
            ("" + $_.ExecutablePath).ToLower().StartsWith($c) -or ("" + $_.CommandLine).ToLower().Contains($c + 'bot.py')
        })
    } catch { return @() }
}

function Principal {
    $kits = Buscar-MigDePrueba
    $hayBot = Test-Path -LiteralPath $App
    Write-Host ''
    Write-Host '  BORRAR TODO ANTES DE INSTALAR' -ForegroundColor White
    Write-Host ''
    Write-Host '  Se borra de esta PC:'
    if ($hayBot) {
        Write-Host "    - Bot Web completo ($App): el programa, los reportes, los flujos, lo descargado,"
        Write-Host '      las facturas ya analizadas, los ajustes de Facturas (empresas, carpetas), la clave y la contraseña'
        Write-Host '      de MIG guardadas, los accesos directos y las tareas programadas del bot.'
    } else {
        Write-Host '    - (Bot Web no está instalado en esta PC.)'
    }
    if ($kits.Count) { foreach ($k in $kits) { Write-Host "    - MIG de prueba: $k" } }
    else { Write-Host '    - (No hay carpetas del MIG de prueba en el Escritorio, Descargas ni Documentos.)' }
    Write-Host ''
    Write-Host '  NO se borran: las fotos de las facturas, Python ni el MIG de verdad.'
    if ($hayBot) { Write-Host '  Antes se guarda un respaldo de los datos de Bot Web en el Escritorio.' }
    Write-Host ''
    if (-not $hayBot -and -not $kits.Count) { Write-Host '  No hay nada que borrar: ya puedes instalar.' -ForegroundColor Green; return }
    if (-not $SinPreguntar) {
        $r = ("" + (Read-Host '  Para seguir escribe BORRAR y pulsa Intro (cualquier otra cosa cancela)')).Trim().ToUpper()
        if ($r -ne 'BORRAR') { Write-Host '  Cancelado: no se borró nada.'; return }
    }

    # 1. Cerrar lo que esté abierto (Bot Web y el MIG de prueba)
    Write-Host ''
    Write-Host '[1/4] Cerrando Bot Web y el MIG de prueba si están abiertos...' -ForegroundColor Cyan
    $procesos = @()
    if ($hayBot) { $procesos += Procesos-En $App }
    foreach ($k in $kits) { $procesos += Procesos-En $k }
    foreach ($p in $procesos) { try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; Info "Cerrado: $($p.Name)" } catch { } }
    if ($procesos.Count) { Start-Sleep -Seconds 2 } else { Info 'No había nada abierto.' }

    # 2. Respaldo de los datos de Bot Web (por si el Bot Web viejo tenía algo que se quiera recuperar)
    Write-Host ''
    Write-Host '[2/4] Respaldo de los datos de Bot Web...' -ForegroundColor Cyan
    if ($hayBot) {
        $piezas = @('datos', 'flujos') | ForEach-Object { Join-Path $App $_ } | Where-Object { Test-Path -LiteralPath $_ }
        if ($piezas) {
            $dondeRespaldo = $Escritorio
            if ($env:BORRAR_RESPALDO_EN) { $dondeRespaldo = $env:BORRAR_RESPALDO_EN }
            $respaldo = Join-Path $dondeRespaldo ('Respaldo Bot Web antes de borrar ({0}).zip' -f (Get-Date -Format 'yyyy-MM-dd HHmm'))
            try { Compress-Archive -LiteralPath $piezas -DestinationPath $respaldo -Force }
            catch { throw "No se pudo guardar el respaldo ($($_.Exception.Message)). No se borró nada." }
            Info "Guardado: $respaldo"
        } else { Info 'No había datos que respaldar.' }
    } else { Info 'Bot Web no está instalado.' }

    # 3. Bot Web, con el desinstalador oficial contestando «sí» a quitarlo y «sí» a borrar los datos
    Write-Host ''
    Write-Host '[3/4] Quitando Bot Web con todos sus datos...' -ForegroundColor Cyan
    if ($hayBot) {
        if (-not (Test-Path -LiteralPath $Desinstalador)) { throw "Falta «Desinstalar Bot Web.cmd» junto a este archivo: extrae el .zip completo." }
        $env:BOTWEB_NO_PREGUNTAR = '1'; $env:BOTWEB_BORRAR_DATOS = '1'; $env:BOTWEB_DESTINO = $Base
        Remove-Item Env:BOTWEB_COPIA, Env:BOTWEB_ORIGEN -ErrorAction SilentlyContinue
        $p = Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -ArgumentList ('/c ""{0}""' -f $Desinstalador) -NoNewWindow -Wait -PassThru
        if (Test-Path -LiteralPath $App) {
            throw "Bot Web no se pudo quitar del todo (quedó $App). Cierra Bot Web y vuelve a abrir este archivo."
        }
        if ($p.ExitCode -ne 0) { Aviso "El desinstalador terminó con código $($p.ExitCode)." }
    } else { Info 'Bot Web no está instalado.' }

    # 4. Las carpetas del MIG de prueba (con lo registrado en él)
    Write-Host ''
    Write-Host '[4/4] Borrando el MIG de prueba...' -ForegroundColor Cyan
    if (-not $kits.Count) { Info 'No había.' }
    foreach ($k in $kits) {
        Remove-Item -LiteralPath $k -Recurse -Force
        Info "Borrado: $k"
        $padre = Split-Path -Parent $k
        if ((Split-Path -Leaf $padre) -like 'MIG de prueba*' -and -not (Get-ChildItem -LiteralPath $padre -Force)) {
            Remove-Item -LiteralPath $padre -Force
        }
    }
    Write-Host ''
    Write-Host '  Listo: la PC quedó sin Bot Web ni las pruebas. Ya puedes instalar «Bot Web con Facturas».' -ForegroundColor Green
}

try {
    Principal
    Pausa
    exit 0
} catch {
    Write-Host ''
    Write-Host "  No se pudo terminar: $($_.Exception.Message)" -ForegroundColor Red
    Pausa
    exit 1
}
