# Muestra en una tabla lo que quedó guardado en el MIG de PRUEBA.
$f = Join-Path (Split-Path -Parent $PSScriptRoot) 'datos\registrado_en_mig_de_prueba.json'
if (-not (Test-Path -LiteralPath $f)) {
    Write-Host ''
    Write-Host '  Todavia no hay nada registrado en el MIG de prueba.'
    Write-Host ''
    [void](Read-Host '  Pulsa Intro para cerrar')
    exit
}
$suplidores = @{}
foreach ($l in Get-Content -LiteralPath (Join-Path $PSScriptRoot 'suplidores_prueba.txt') -Encoding UTF8) {
    $p = $l.Split(';'); if ($p.Count -ge 2 -and -not $l.StartsWith('#')) { $suplidores[$p[0]] = $p[1] }
}
$r = Get-Content -LiteralPath $f -Raw -Encoding UTF8 | ConvertFrom-Json
$filas = $r | ForEach-Object {
    [pscustomobject][ordered]@{
        Empresa = $_.empresa; Suplidor = ('{0} {1}' -f $_.suplidor, $suplidores[$_.suplidor]); RNC = $_.rnc
        Numero = $_.numero; NCF = $_.ncf; Tipo = $_.tipo_comprobante; Fecha = $_.fecha
        Subtotal = $_.subtotal; ITBIS = $_.itbis; Propina = $_.propina; Neto = $_.neto; Retencion = $_.cod_retencion
        'ITBIS al costo' = $_.itbis_al_costo; Impreso = $_.impreso
    }
}
Write-Host ("  {0} factura(s) registradas en el MIG de prueba." -f @($filas).Count)
$filas | Out-GridView -Title 'Registrado en el MIG de PRUEBA' -Wait
