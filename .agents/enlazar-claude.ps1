# Enlaza las skills de SIGECAP mediante junctions de Windows.
$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent $PSScriptRoot
$origen = Join-Path $raiz '.agents\skills'
$destino = Join-Path $raiz '.claude\skills'
$skills = @(Get-ChildItem -LiteralPath $origen -Directory | Where-Object {
    Test-Path -LiteralPath (Join-Path $_.FullName 'SKILL.md') -PathType Leaf
})
if ($skills.Count -eq 0) {
    throw 'No se encontraron skills en .agents/skills.'
}

New-Item -ItemType Directory -Force -Path $destino | Out-Null
$existentes = Get-ChildItem -LiteralPath $destino -Force
foreach ($skill in $skills) {
    $enlace = Join-Path $destino $skill.Name
    $existente = $existentes | Where-Object Name -EQ $skill.Name
    if ($existente) {
        if ($existente.LinkType -eq 'Junction' -and $existente.Target -eq $skill.FullName -and
            (Test-Path -LiteralPath (Join-Path $enlace 'SKILL.md') -PathType Leaf)) {
            Write-Host "Ya enlazada: $($skill.Name)"
            continue
        }
        throw "El destino $($skill.Name) esta ocupado o apunta a otra ubicacion. Revisa el elemento existente."
    }

    New-Item -ItemType Junction -Path $enlace -Target $skill.FullName | Out-Null
    Write-Host "Enlazada: $($skill.Name)"
}
