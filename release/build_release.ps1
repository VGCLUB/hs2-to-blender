<#
.SYNOPSIS
    Construit une release complete HS2 -> Blender -> Unity :
      - HS2_Character_Importer.unitypackage
      - Add-ons Blender zippes (hs2_to_blender_importer.zip, hs2_to_unity_exporter.zip)
      - Plugin HS2 (hs2_plugin/HS22Blender.dll)
      - Installateur Windows interactif (Installer.bat + Install_HS2_Pipeline.ps1)
      - Archive finale ZIP prete a distribuer dans dist/
#>
param(
    [string]$Version = "1.3.5",
    [string]$OutRoot = ""
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if ([string]::IsNullOrWhiteSpace($OutRoot)) {
    $OutRoot = Join-Path $RepoRoot "dist"
}

$ReleaseName = "HS2_to_Unity_Release_v$Version"
$StageDir    = Join-Path $OutRoot $ReleaseName
$ZipOut      = Join-Path $OutRoot "$ReleaseName.zip"

Write-Host "=== Build Release $ReleaseName ===" -ForegroundColor Cyan

# 1. Verifier que export_core.py et blender_export_to_unity.py sont synchronises
$srcExport = Join-Path $RepoRoot "unity_export\blender_export_to_unity.py"
$addonExportCore = Join-Path $RepoRoot "blender_addon\hs2_to_unity_exporter\export_core.py"
Copy-Item -Path $srcExport -Destination $addonExportCore -Force

# 2. Preparer le dossier de staging
if (Test-Path $StageDir) { Remove-Item $StageDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $StageDir "hs2_plugin") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $StageDir "blender") | Out-Null

# 3. Copier le plugin HS2
$dllSrc = Join-Path $RepoRoot "hs2_plugin\HS22Blender.dll"
if (-not (Test-Path $dllSrc)) { throw "HS22Blender.dll introuvable : $dllSrc" }
Copy-Item -Path $dllSrc -Destination (Join-Path $StageDir "hs2_plugin\HS22Blender.dll") -Force
Write-Host "[OK] hs2_plugin/HS22Blender.dll"

# 4. Zipper les deux add-ons Blender (sans __pycache__)
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Zip-BlenderAddon([string]$AddonFolder, [string]$ZipDest) {
    $parentName = Split-Path -Leaf $AddonFolder
    if (Test-Path $ZipDest) { Remove-Item $ZipDest -Force }
    $zip = [System.IO.Compression.ZipFile]::Open($ZipDest, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        Get-ChildItem -Path $AddonFolder -Recurse -File | Where-Object {
            $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pyc'
        } | ForEach-Object {
            $rel = $_.FullName.Substring($AddonFolder.Length).TrimStart('\', '/')
            $entryName = "$parentName/$($rel -replace '\\', '/')"
            [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $_.FullName, $entryName, [System.IO.Compression.CompressionLevel]::Optimal) | Out-Null
        }
    }
    finally {
        $zip.Dispose()
    }
}

Zip-BlenderAddon (Join-Path $RepoRoot "blender_addon\hs2_to_blender_importer") (Join-Path $StageDir "blender\hs2_to_blender_importer.zip")
Write-Host "[OK] blender/hs2_to_blender_importer.zip"
Zip-BlenderAddon (Join-Path $RepoRoot "blender_addon\hs2_to_unity_exporter") (Join-Path $StageDir "blender\hs2_to_unity_exporter.zip")
Write-Host "[OK] blender/hs2_to_unity_exporter.zip"

# 5. Generer HS2_Character_Importer.unitypackage
$UnityPkgOut = Join-Path $StageDir "HS2_Character_Importer.unitypackage"
$PackScript  = Join-Path $RepoRoot "release\pack_unitypackage.py"
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw "Python est requis dans le PATH pour generer le .unitypackage." }
& python $PackScript --repo $RepoRoot --out $UnityPkgOut
if ($LASTEXITCODE -ne 0) { throw "Echec de pack_unitypackage.py" }
Write-Host "[OK] HS2_Character_Importer.unitypackage"

# 6. Copier l'installateur et la notice
Copy-Item -Path (Join-Path $RepoRoot "release\Installer.bat") -Destination (Join-Path $StageDir "Installer.bat") -Force
Copy-Item -Path (Join-Path $RepoRoot "release\Install_HS2_Pipeline.ps1") -Destination (Join-Path $StageDir "Install_HS2_Pipeline.ps1") -Force

$readmeTxt = @"
HS2 -> Blender -> Unity Pipeline (v$Version)
============================================

Contenu de cette release :
  1. Installer.bat / Install_HS2_Pipeline.ps1
       - Verifie la presence et la version de BepInEx dans Honey Select 2 (min 5.4.21.0, 5.x x64)
         et propose son installation automatique si absent ou obsolete.
       - Deploie hs2_plugin\HS22Blender.dll dans <HS2>\BepInEx\plugins\.
       - Installe et active les deux add-ons Blender (hs2_to_blender_importer & hs2_to_unity_exporter).
  2. HS2_Character_Importer.unitypackage
       - Importeur Unity URP (GameObject > HS2 > Importer un personnage...),
         shader HS2/FaceLit (sourcils en calque separe UV2), cils natifs Alpha Blend,
         Magica Cloth 2 setup, LookAtIK, et scripts Python Blender embarques.

Installation rapide :
  1. Double-cliquez sur Installer.bat, indiquez les chemins de HS2 et Blender, puis cliquez sur Installer.
  2. Dans votre projet Unity (URP), glissez-deposez HS2_Character_Importer.unitypackage (ou Assets > Import Package > Custom Package).
  3. Dans HS2 / StudioNEOV2, exportez votre personnage avec HS22Blender (Ctrl+Shift+B ou menu), puis importez-le dans Unity via GameObject > HS2 > Importer un personnage...
"@
Set-Content -Path (Join-Path $StageDir "README_INSTALLATION.txt") -Value $readmeTxt -Encoding UTF8

# 7. Zipper la release complete
if (Test-Path $ZipOut) { Remove-Item $ZipOut -Force }
[System.IO.Compression.ZipFile]::CreateFromDirectory($StageDir, $ZipOut, [System.IO.Compression.CompressionLevel]::Optimal, $true)

$zipSizeMb = [Math]::Round((Get-Item $ZipOut).Length / 1MB, 2)
Write-Host ""
Write-Host "=== Release generee avec succes ===" -ForegroundColor Green
Write-Host "Dossier : $StageDir"
Write-Host "Archive : $ZipOut ($zipSizeMb Mo)"
