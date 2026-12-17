<# : Inspeccionar MIG - doble clic.  SOLO LEE las ventanas de MIG: no escribe, no pulsa nada, no toca la base de datos.
@echo off
setlocal
chcp 65001 >nul
title Inspeccionar MIG
set "INSP_SCRIPT=%~f0"
set "INSP_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "INSP_PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
"%INSP_PS%" -NoProfile -ExecutionPolicy Bypass -STA -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($env:INSP_SCRIPT, [Text.Encoding]::UTF8)))"
set "INSP_CODIGO=%errorlevel%"
endlocal & exit /b %INSP_CODIGO%
#>

# ============================================================================================================
#  Inspector de MIG 5.0 (un solo archivo: arriba, unas lineas para Windows; aqui, el inspector en PowerShell).
#
#  Para automatizar el «Registro de créditos» hace falta saber cómo está hecha cada pantalla por dentro (el nombre
#  interno de cada campo y botón).  Este programa:
#    - busca las ventanas abiertas de MIG (SCP, SCG, MENU PRINCIPAL, COMPAÑIAS…);
#    - anota cada control: tipo, nombre interno, texto, posición, opciones de las listas;
#    - guarda una imagen de cada ventana;
#    - lo deja todo en el Escritorio: «Inspeccion MIG\<fecha y hora>».
#
#  NO escribe en MIG, NO pulsa botones, NO cambia nada.  Los campos de contraseña NUNCA se leen.
#
#  Variables de prueba (ocultas):
#    INSP_PATRON=texto      buscar ventanas cuyo título contenga este texto (en vez de las de MIG)
#    INSP_SIN_ESPERA=1      no hacer la cuenta atrás ni esperar Intro al final
#    INSP_CARPETA=C:\…      dónde dejar los resultados (en vez del Escritorio)
# ============================================================================================================

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Drawing, System.Windows.Forms

Add-Type @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Text;
public static class InspNativo {
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint flags);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, EnumProc f, IntPtr l);
    [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr h);
    [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32.dll", EntryPoint = "GetWindowLong")] static extern int GetWindowLong32(IntPtr h, int i);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessage(string s);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, StringBuilder l, uint f, uint t, out IntPtr r);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint f, uint t, out IntPtr r);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint a, bool i, uint pid);
    [DllImport("kernel32.dll")] static extern IntPtr VirtualAllocEx(IntPtr p, IntPtr a, UIntPtr s, uint t, uint pr);
    [DllImport("kernel32.dll")] static extern bool VirtualFreeEx(IntPtr p, IntPtr a, UIntPtr s, uint t);
    [DllImport("kernel32.dll")] static extern bool ReadProcessMemory(IntPtr p, IntPtr a, byte[] b, UIntPtr s, out UIntPtr r);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    const uint SMTO = 2;   // SMTO_ABORTIFHUNG
    const uint ESPERA = 700;

    public static int[] Rect(IntPtr h) { RECT r; if (!GetWindowRect(h, out r)) return null; return new int[] { r.L, r.T, r.R - r.L, r.B - r.T }; }
    public static int Estilo(IntPtr h) { return GetWindowLong32(h, -16); }
    public static string Clase(IntPtr h) { var s = new StringBuilder(256); GetClassName(h, s, 256); return s.ToString(); }

    // Hijos DIRECTOS de una ventana, en orden.
    public static IntPtr[] Hijos(IntPtr padre) {
        var lista = new List<IntPtr>();
        EnumChildWindows(padre, (h, l) => { if (GetParent(h) == padre) lista.Add(h); return true; }, IntPtr.Zero);
        return lista.ToArray();
    }

    // ¿Es un campo de contraseña?  (estilo ES_PASSWORD o un carácter de máscara puesto).  Entonces no se lee NADA.
    public static bool EsClave(IntPtr h) {
        string c = Clase(h).ToUpperInvariant();
        if (!c.Contains("EDIT")) return false;
        if ((Estilo(h) & 0x20) != 0) return true;
        IntPtr r; SendMessageTimeout(h, 0x00D2, IntPtr.Zero, IntPtr.Zero, SMTO, ESPERA, out r);   // EM_GETPASSWORDCHAR
        return r != IntPtr.Zero;
    }

    public static string Texto(IntPtr h) {
        if (EsClave(h)) return null;
        IntPtr largo; if (SendMessageTimeout(h, 0x000E, IntPtr.Zero, IntPtr.Zero, SMTO, ESPERA, out largo) == IntPtr.Zero) return null;
        int n = Math.Min((int)largo, 4000);
        var s = new StringBuilder(n + 1); IntPtr r;
        if (SendMessageTimeout(h, 0x000D, (IntPtr)(n + 1), s, SMTO, ESPERA, out r) == IntPtr.Zero) return null;   // WM_GETTEXT
        return s.ToString();
    }

    // Nombre interno de un control de Windows Forms («txtNumero», «btnSalvar»…): mensaje WM_GETCONTROLNAME, que el
    // propio control contesta escribiendo su nombre en un búfer.  Solo lectura.  "" si no es Windows Forms.
    public static string NombreInterno(IntPtr h) {
        if (!Clase(h).StartsWith("WindowsForms", StringComparison.OrdinalIgnoreCase)) return "";
        uint msg = RegisterWindowMessage("WM_GETCONTROLNAME");
        uint pid; GetWindowThreadProcessId(h, out pid);
        IntPtr proc = OpenProcess(0x0008 | 0x0010 | 0x0020, false, pid);
        if (proc == IntPtr.Zero) return "";
        const int TAM = 1024;
        IntPtr buf = VirtualAllocEx(proc, IntPtr.Zero, (UIntPtr)TAM, 0x3000, 0x04);
        try {
            if (buf == IntPtr.Zero) return "";
            IntPtr r;
            if (SendMessageTimeout(h, msg, (IntPtr)TAM, buf, SMTO, ESPERA, out r) == IntPtr.Zero) return "";
            var datos = new byte[TAM]; UIntPtr leidos;
            if (!ReadProcessMemory(proc, buf, datos, (UIntPtr)TAM, out leidos)) return "";
            string s = Encoding.Unicode.GetString(datos);
            int fin = s.IndexOf('\0'); return fin >= 0 ? s.Substring(0, fin) : s;
        } finally {
            if (buf != IntPtr.Zero) VirtualFreeEx(proc, buf, UIntPtr.Zero, 0x8000);
            CloseHandle(proc);
        }
    }

    // Opciones de una lista desplegable (sin abrirla).
    public static string[] Opciones(IntPtr h) {
        var res = new List<string>();
        IntPtr n; if (SendMessageTimeout(h, 0x0146, IntPtr.Zero, IntPtr.Zero, SMTO, ESPERA, out n) == IntPtr.Zero) return res.ToArray();   // CB_GETCOUNT
        int cuantos = Math.Min((int)n, 300);
        for (int i = 0; i < cuantos; i++) {
            IntPtr largo; SendMessageTimeout(h, 0x0149, (IntPtr)i, IntPtr.Zero, SMTO, ESPERA, out largo);   // CB_GETLBTEXTLEN
            int l = (int)largo; if (l < 0 || l > 2000) { res.Add("?"); continue; }
            var s = new StringBuilder(l + 1); IntPtr r;
            SendMessageTimeout(h, 0x0148, (IntPtr)i, s, SMTO, ESPERA, out r);   // CB_GETLBTEXT
            res.Add(s.ToString());
        }
        return res.ToArray();
    }

    public static bool Capturar(IntPtr h, string ruta) {
        RECT r; if (!GetWindowRect(h, out r)) return false;
        int w = r.R - r.L, a = r.B - r.T; if (w <= 0 || a <= 0) return false;
        using (var bmp = new Bitmap(w, a, PixelFormat.Format32bppArgb)) {
            using (var g = Graphics.FromImage(bmp)) {
                IntPtr hdc = g.GetHdc();
                bool ok = PrintWindow(h, hdc, 2);           // PW_RENDERFULLCONTENT: aunque esté tapada
                g.ReleaseHdc(hdc);
                if (!ok) return false;
            }
            bmp.Save(ruta, ImageFormat.Png);
        }
        return true;
    }
}
'@ -ReferencedAssemblies System.Drawing
[void][InspNativo]::SetProcessDPIAware()

$SinEspera = ($env:INSP_SIN_ESPERA -eq '1')
$Patrones = @('SCP', 'SCG', 'MENU PRINCIPAL', 'COMPAÑIAS', 'COMPANIAS', 'MIG', 'Login', 'Registro', 'Consulta',
              'INGRESO', 'ACCESO', 'ENTRADA', 'SESION', 'SESIÓN', 'CONTRASE', 'USUARIO', 'COMPROBANTES')   # entrada y avisos
# Nunca los navegadores ni Windows (podrían tener un título parecido)
$NoSonMig = @('chrome', 'msedge', 'firefox', 'opera', 'brave', 'iexplore', 'msedgewebview2', 'explorer', 'claude',
              'ApplicationFrameHost', 'SystemSettings', 'Code', 'powershell', 'cmd', 'WindowsTerminal')
if ($env:INSP_PATRON) { $Patrones = @($env:INSP_PATRON) }
$MaxNodos = 4000

function Pausa { if (-not $SinEspera) { Write-Host ''; [void](Read-Host 'Pulsa Intro para cerrar esta ventana') } }

Write-Host ''
Write-Host '  Inspector de MIG (solo lee las ventanas: no cambia nada)' -ForegroundColor White
Write-Host '  Deja abierta en MIG la pantalla que quieras inspeccionar (por ejemplo «SCP- Creditos»).'
if (-not $SinEspera) {
    Write-Host ''
    for ($i = 5; $i -ge 1; $i--) { Write-Host ("  Empieza en {0} s… (puedes hacer clic en MIG mientras tanto)" -f $i); Start-Sleep -Seconds 1 }
}

$UIA = [Windows.Automation.AutomationElement]
$hijos = $UIA::RootElement.FindAll([Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition)

# --- 1. las ventanas de MIG: todas las de un proceso que tenga alguna ventana con un título de MIG
$candidatas = @()
foreach ($v in $hijos) {
    try { $t = $v.Current.Name; $procId = $v.Current.ProcessId } catch { continue }
    if ($procId -eq $PID) { continue }
    try { if ($NoSonMig -contains (Get-Process -Id $procId -ErrorAction Stop).ProcessName) { continue } } catch { continue }
    foreach ($p in $Patrones) { if ($t -and $t.ToUpper().Contains($p.ToUpper())) { $candidatas += $procId; break } }
}
$procesos = @($candidatas | Sort-Object -Unique)
if (-not $procesos.Count) {
    Write-Host ''
    Write-Host '  No encontré ninguna ventana de MIG abierta.' -ForegroundColor Red
    Write-Host '  Abre MIG, entra con tu usuario, abre la pantalla (por ejemplo «SCP- Creditos») y vuelve a abrir este archivo.'
    Pausa; exit 1
}

$fecha = Get-Date -Format 'yyyy-MM-dd HH.mm.ss'
$base = if ($env:INSP_CARPETA) { $env:INSP_CARPETA } else { Join-Path ([Environment]::GetFolderPath('Desktop')) 'Inspeccion MIG' }
$carpeta = Join-Path $base $fecha
New-Item -ItemType Directory -Force -Path $carpeta | Out-Null

# --- 2. el programa (con qué está hecho: .NET WinForms, VB6…)
$infoProcesos = @()
foreach ($procId in $procesos) {
    $pr = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if (-not $pr) { continue }
    $ruta = $null; $version = $null; $fabricante = $null; $net = $null; $vb6 = $null
    try { $ruta = $pr.MainModule.FileName; $version = $pr.MainModule.FileVersionInfo.FileVersion; $fabricante = $pr.MainModule.FileVersionInfo.CompanyName } catch { }
    try { $mods = @($pr.Modules | ForEach-Object { $_.ModuleName.ToLower() }); $net = [bool]($mods | Where-Object { $_ -in @('clr.dll', 'mscorwks.dll', 'coreclr.dll') }); $vb6 = $mods -contains 'msvbvm60.dll' } catch { }
    $infoProcesos += [ordered]@{ pid = $procId; nombre = $pr.ProcessName; ruta = $ruta; version = $version; fabricante = $fabricante; dotnet = $net; vb6 = $vb6 }
}

# --- 3. controles de Windows (lo principal: nombre interno, texto, posición)
$script:nodos = 0
function TipoDe([string]$clase, [int]$estilo) {
    $c = $clase.ToUpper()
    if ($c -match 'EDIT|RICHEDIT') { return 'Campo' }
    if ($c -match 'STATIC') { return 'Rotulo' }
    if ($c -match 'COMBOBOX') { return 'Lista' }
    if ($c -match 'BUTTON') {
        switch ($estilo -band 0xF) { 2 { return 'Casilla' } 3 { return 'Casilla' } 4 { return 'Opcion' } 9 { return 'Opcion' } 7 { return 'Marco' } default { return 'Boton' } }
    }
    if ($c -match 'SYSLISTVIEW|LISTBOX') { return 'ListaFilas' }
    if ($c -match 'DATAGRIDVIEW|GRID|MSFLEX|SPREAD') { return 'Tabla' }
    if ($c -match 'SYSTABCONTROL|TABCONTROL') { return 'Pestanas' }
    if ($c -match 'DATETIMEPICK') { return 'Fecha' }
    if ($c -match 'TOOLBAR') { return 'BarraHerramientas' }
    if ($c -match 'WINDOW') { return 'Contenedor' }
    return 'Otro'
}
function Control([IntPtr]$h, [int]$prof) {
    if ($script:nodos -ge $MaxNodos) { return $null }
    $script:nodos++
    $clase = [InspNativo]::Clase($h)
    $estilo = [InspNativo]::Estilo($h)
    $tipo = TipoDe $clase $estilo
    $clave = [InspNativo]::EsClave($h)
    $n = [ordered]@{
        tipo = $tipo; nombre_interno = [InspNativo]::NombreInterno($h)
        texto = $(if ($clave) { '(contraseña: no se lee)' } else { [InspNativo]::Texto($h) })
        clase = $clase; id = [InspNativo]::GetDlgCtrlID($h); hwnd = [int64]$h; rect = [InspNativo]::Rect($h)
        visible = [InspNativo]::IsWindowVisible($h); activo = [InspNativo]::IsWindowEnabled($h); estilo = ('0x{0:X8}' -f $estilo)
    }
    if ($tipo -eq 'Lista') { $ops = [InspNativo]::Opciones($h); if ($ops.Count) { $n.opciones = @($ops) } }
    $hs = @()
    foreach ($x in [InspNativo]::Hijos($h)) { $c = Control $x ($prof + 1); if ($c) { $hs += $c } }
    if ($hs.Count) { $n.hijos = $hs }
    return $n
}
function LineaControl($n, [int]$prof, $sb) {
    $r = if ($n.rect) { '@{0},{1} {2}x{3}' -f $n.rect[0], $n.rect[1], $n.rect[2], $n.rect[3] } else { '' }
    $extra = @()
    if ($n.nombre_interno) { $extra += "nombre=$($n.nombre_interno)" }
    if ($n.opciones) { $extra += "opciones=[" + ($n.opciones -join ' | ') + "]" }
    if (-not $n.visible) { $extra += 'oculto' }
    if (-not $n.activo) { $extra += 'desactivado' }
    $txt = if ($null -ne $n.texto) { $n.texto -replace "`r?`n", ' ⏎ ' } else { '' }
    if ($txt.Length -gt 120) { $txt = $txt.Substring(0, 120) + '…' }
    [void]$sb.AppendLine(('{0}{1} «{2}» {3} {4}' -f ('  ' * $prof), $n.tipo, $txt, ($extra -join ' '), $r).TrimEnd())
    foreach ($h in $n.hijos) { LineaControl $h ($prof + 1) $sb }
}

# --- 4. vista de automatización (para tablas y listas que no son controles de Windows)
function NodoUia($e, [int]$prof) {
    if ($script:nodos -ge $MaxNodos -or $prof -gt 30) { return $null }
    $script:nodos++
    $c = $e.Current
    $h = [IntPtr]$c.NativeWindowHandle
    $oculta = ($h -ne [IntPtr]::Zero -and [InspNativo]::EsClave($h))
    try { if ($c.IsPassword) { $oculta = $true } } catch { }
    $n = [ordered]@{ tipo = ($c.ControlType.ProgrammaticName -replace '^ControlType\.', ''); nombre = $(if ($oculta) { '(contraseña: no se lee)' } else { $c.Name })
                     id = $c.AutomationId; clase = $c.ClassName; hwnd = [int64]$h }
    $hs = @()
    $w = [Windows.Automation.TreeWalker]::RawViewWalker
    try { $x = $w.GetFirstChild($e) } catch { $x = $null }
    while ($x -ne $null) {
        $y = NodoUia $x ($prof + 1); if ($y) { $hs += $y }
        try { $x = $w.GetNextSibling($x) } catch { $x = $null }
    }
    if ($hs.Count) { $n.hijos = $hs }
    return $n
}
function LineaUia($n, [int]$prof, $sb) {
    if (-not $n.hwnd -or $prof -eq 0) {         # solo lo que NO es un control de Windows (ya está arriba)
        $nom = "$($n.nombre)" -replace "`r?`n", ' ⏎ '; if ($nom.Length -gt 120) { $nom = $nom.Substring(0, 120) + '…' }
        [void]$sb.AppendLine(('{0}{1} «{2}» {3}' -f ('  ' * $prof), $n.tipo, $nom, $(if ($n.id) { "id=$($n.id)" } else { '' })).TrimEnd())
    }
    foreach ($h in $n.hijos) { LineaUia $h ($prof + 1) $sb }
}

$ventanas = @()
$texto = New-Object Text.StringBuilder
[void]$texto.AppendLine("Inspección de MIG — $fecha")
$pant = [Windows.Forms.Screen]::PrimaryScreen.Bounds
[void]$texto.AppendLine("Equipo: Windows $([Environment]::OSVersion.Version), pantalla: $($pant.Width)x$($pant.Height)")
foreach ($p in $infoProcesos) { [void]$texto.AppendLine("Programa: $($p.nombre) · $($p.ruta) · versión $($p.version) · $($p.fabricante) · .NET=$($p.dotnet) · VB6=$($p.vb6)") }
[void]$texto.AppendLine('')

$num = 0
foreach ($v in $hijos) {
    try { $procId = $v.Current.ProcessId } catch { continue }
    if ($procesos -notcontains $procId) { continue }
    $num++
    $titulo = $v.Current.Name
    Write-Host ("  Leyendo la ventana «{0}»…" -f $titulo)
    $hwnd = [IntPtr]$v.Current.NativeWindowHandle
    $controles = if ($hwnd -ne [IntPtr]::Zero) { Control $hwnd 0 } else { $null }
    $uia = NodoUia $v 0
    $img = $null
    if ($hwnd -ne [IntPtr]::Zero) {
        $nombreImg = ('{0:00} {1}.png' -f $num, ($titulo -replace '[\\/:*?"<>|]', '_'))
        try { if ([InspNativo]::Capturar($hwnd, (Join-Path $carpeta $nombreImg))) { $img = $nombreImg } } catch { }
    }
    $ventanas += [ordered]@{ titulo = $titulo; imagen = $img; controles = $controles; uia = $uia }
    [void]$texto.AppendLine(('=' * 100))
    [void]$texto.AppendLine("VENTANA «$titulo»" + $(if ($img) { "  (imagen: $img)" } else { '' }))
    [void]$texto.AppendLine(('=' * 100))
    if ($controles) { LineaControl $controles 0 $texto }
    $sbU = New-Object Text.StringBuilder
    LineaUia $uia 0 $sbU
    if (($sbU.ToString() -split "`n").Count -gt 2) {
        [void]$texto.AppendLine('')
        [void]$texto.AppendLine('  -- elementos que no son controles de Windows (tablas, filas…) --')
        [void]$texto.Append($sbU.ToString())
    }
    [void]$texto.AppendLine('')
}

$datos = [ordered]@{ fecha = $fecha; programas = $infoProcesos; ventanas = $ventanas; nodos = $script:nodos }
$json = $datos | ConvertTo-Json -Depth 100
[IO.File]::WriteAllText((Join-Path $carpeta 'mig_estructura.json'), $json, (New-Object Text.UTF8Encoding($false)))
[IO.File]::WriteAllText((Join-Path $carpeta 'mig_estructura.txt'), $texto.ToString(), (New-Object Text.UTF8Encoding($false)))

Write-Host ''
Write-Host ("  Listo: {0} ventana(s), {1} elementos." -f $num, $script:nodos) -ForegroundColor Green
Write-Host "  Carpeta: $carpeta"
Write-Host '  Comprime esa carpeta y envíala.'
if (-not $SinEspera) { try { Start-Process explorer.exe $carpeta } catch { } }
Pausa
exit 0
