<#
.SYNOPSIS
    Installateur HS2 -> Blender -> Unity (HS22Blender + Add-ons Blender + Verification BepInEx).
.DESCRIPTION
    Deploie le plugin HS22Blender.dll dans Honey Select 2 apres verification de BepInEx
    (version minimale compatible 5.4.21.0, < 6.0.0) avec option de telechargement/installation
    automatique de BepInEx 5.4.23.2 x64, puis installe et active les deux add-ons Blender
    (hs2_to_blender_importer et hs2_to_unity_exporter).
    Peut s'executer avec interface graphique (defaut) ou en ligne de commande (-Silent).
#>
param(
    [string]$Hs2Dir = "",
    [string]$BlenderExe = "",
    [switch]$InstallBepInEx,
    [switch]$SkipHS2,
    [switch]$SkipBlender,
    [switch]$Silent
)

$ErrorActionPreference = "Stop"

# --- Configuration versions compatibles ---
$MIN_BEPINEX_VERSION = [Version]"5.4.21.0"
$MAX_BEPINEX_MAJOR   = 5
$BEPINEX_REC_VERSION = "5.4.23.2"
$BEPINEX_ZIP_URL     = "https://github.com/BepInEx/BepInEx/releases/download/v5.4.23.2/BepInEx_win_x64_5.4.23.2.zip"
$BEPINEX_PAGE_URL    = "https://github.com/BepInEx/BepInEx/releases"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PluginDll = Join-Path $ScriptDir "hs2_plugin\HS22Blender.dll"
$AddonImporterZip = Join-Path $ScriptDir "blender\hs2_to_blender_importer.zip"
$AddonExporterZip = Join-Path $ScriptDir "blender\hs2_to_unity_exporter.zip"
$UnityPkgPath     = Join-Path $ScriptDir "HS2_Character_Importer.unitypackage"

# --- Utilitaires de detection & verification ---

function Find-DefaultBlenderExe {
    $candidates = @()
    $root = Join-Path $env:ProgramFiles "Blender Foundation"
    if (Test-Path $root) {
        Get-ChildItem -Path $root -Directory | Sort-Object Name -Descending | ForEach-Object {
            $exe = Join-Path $_.FullName "blender.exe"
            if (Test-Path $exe) { $candidates += $exe }
        }
    }
    if ($candidates.Count -gt 0) { return $candidates[0] }
    return ""
}

function Find-DefaultHs2Dir {
    $guesses = @(
        "E:\mega\hs2",
        "D:\Games\HoneySelect2",
        "C:\Games\HoneySelect2",
        "D:\HoneySelect2",
        "C:\illusion\HoneySelect2"
    )
    foreach ($g in $guesses) {
        if (Test-Path $g) {
            if ((Test-Path (Join-Path $g "HoneySelect2.exe")) -or
                (Test-Path (Join-Path $g "StudioNEOV2.exe")) -or
                (Test-Path (Join-Path $g "InitSetting.exe"))) {
                return $g
            }
        }
    }
    return ""
}

function Test-Hs2Folder([string]$Dir) {
    if ([string]::IsNullOrWhiteSpace($Dir) -or -not (Test-Path $Dir)) { return $false }
    return (Test-Path (Join-Path $Dir "HoneySelect2.exe")) -or
           (Test-Path (Join-Path $Dir "StudioNEOV2.exe")) -or
           (Test-Path (Join-Path $Dir "InitSetting.exe"))
}

function Get-BepInExStatus([string]$Dir) {
    $res = [PSCustomObject]@{
        Installed    = $false
        Compatible   = $false
        Version      = $null
        VersionText  = "Absent"
        HasDoorstop  = $false
        Message      = "BepInEx non detecte dans ce dossier."
    }
    if (-not (Test-Path $Dir)) { return $res }

    $coreDll = Join-Path $Dir "BepInEx\core\BepInEx.dll"
    $res.HasDoorstop = (Test-Path (Join-Path $Dir "winhttp.dll")) -and (Test-Path (Join-Path $Dir "doorstop_config.ini"))

    if (-not (Test-Path $coreDll)) {
        $res.Message = "BepInEx absent (BepInEx\core\BepInEx.dll introuvable). Version minimale requise : $MIN_BEPINEX_VERSION (5.x x64)."
        return $res
    }

    $res.Installed = $true
    try {
        $vi = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($coreDll)
        $rawVer = if ($vi.FileVersion) { $vi.FileVersion } else { $vi.ProductVersion }
        if ($rawVer -match '^(\d+\.\d+\.\d+(?:\.\d+)?)') {
            $parsed = [Version]$Matches[1]
            $res.Version = $parsed
            $res.VersionText = $parsed.ToString()
            if ($parsed.Major -gt $MAX_BEPINEX_MAJOR) {
                $res.Compatible = $false
                $res.Message = "BepInEx $parsed detecte (v6+), incompatible avec HS2 (BepInEx 5.x x64 requis, min $MIN_BEPINEX_VERSION)."
            }
            elseif ($parsed -lt $MIN_BEPINEX_VERSION) {
                $res.Compatible = $false
                $res.Message = "BepInEx $parsed trop ancien (minimum requis : $MIN_BEPINEX_VERSION)."
            }
            elseif (-not $res.HasDoorstop) {
                $res.Compatible = $false
                $res.Message = "BepInEx $parsed present mais winhttp.dll ou doorstop_config.ini manquant."
            }
            else {
                $res.Compatible = $true
                $res.Message = "BepInEx $parsed detecte et compatible (min $MIN_BEPINEX_VERSION)."
            }
        }
        else {
            $res.VersionText = $rawVer
            $res.Message = "Version BepInEx illisible ($rawVer)."
        }
    }
    catch {
        $res.Message = "Impossible de lire la version de BepInEx.dll : $($_.Exception.Message)"
    }
    return $res
}

function Install-BepInExAuto([string]$Dir, [scriptblock]$LogFn) {
    & $LogFn "Telechargement de BepInEx $BEPINEX_REC_VERSION (x64) depuis GitHub..."
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $tmpZip = Join-Path $env:TEMP "BepInEx_win_x64_$BEPINEX_REC_VERSION.zip"
    Invoke-WebRequest -Uri $BEPINEX_ZIP_URL -OutFile $tmpZip -UseBasicParsing
    & $LogFn "Extraction de BepInEx dans $Dir ..."
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($tmpZip)
    try {
        foreach ($entry in $zip.Entries) {
            $dest = Join-Path $Dir $entry.FullName
            if ($entry.FullName.EndsWith("/") -or $entry.FullName.EndsWith("\")) {
                New-Item -ItemType Directory -Force -Path $dest | Out-Null
            }
            else {
                $parent = Split-Path -Parent $dest
                if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
                [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
            }
        }
    }
    finally {
        $zip.Dispose()
    }
    Remove-Item $tmpZip -Force -ErrorAction SilentlyContinue
    & $LogFn "BepInEx $BEPINEX_REC_VERSION installe avec succes."
}

function Get-BlenderMajorMinor([string]$ExePath) {
    $out = & $ExePath --version 2>&1 | Out-String
    if ($out -match 'Blender\s+(\d+\.\d+)') {
        return $Matches[1]
    }
    return $null
}

function Deploy-Hs2Plugin([string]$Dir, [scriptblock]$LogFn) {
    if (-not (Test-Path $PluginDll)) {
        throw "Fichier plugin introuvable : $PluginDll"
    }
    $pluginsDir = Join-Path $Dir "BepInEx\plugins"
    New-Item -ItemType Directory -Force -Path $pluginsDir | Out-Null
    $dest = Join-Path $pluginsDir "HS22Blender.dll"
    Copy-Item -Path $PluginDll -Destination $dest -Force
    & $LogFn "Plugin HS2 copie : $dest"
}

function Deploy-BlenderAddons([string]$ExePath, [scriptblock]$LogFn) {
    if (-not (Test-Path $ExePath)) { throw "blender.exe introuvable : $ExePath" }
    $ver = Get-BlenderMajorMinor $ExePath
    if (-not $ver) { throw "Impossible de determiner la version de Blender via : $ExePath --version" }
    & $LogFn "Blender detecte : version $ver ($ExePath)"

    $addonsDir = Join-Path $env:APPDATA "Blender Foundation\Blender\$ver\scripts\addons"
    New-Item -ItemType Directory -Force -Path $addonsDir | Out-Null

    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    foreach ($pair in @(
        @{ Zip = $AddonImporterZip; Module = "hs2_to_blender_importer" },
        @{ Zip = $AddonExporterZip; Module = "hs2_to_unity_exporter" }
    )) {
        if (-not (Test-Path $pair.Zip)) { throw "Archive add-on introuvable : $($pair.Zip)" }
        $targetDir = Join-Path $addonsDir $pair.Module
        if (Test-Path $targetDir) { Remove-Item $targetDir -Recurse -Force }
        [System.IO.Compression.ZipFile]::ExtractToDirectory($pair.Zip, $addonsDir)
        & $LogFn "Add-on installe : $($pair.Module) -> $targetDir"
    }

    & $LogFn "Activation automatique des add-ons dans les preferences Blender..."
    $pyExpr = "import bpy; bpy.ops.preferences.addon_enable(module='hs2_to_blender_importer'); bpy.ops.preferences.addon_enable(module='hs2_to_unity_exporter'); bpy.ops.wm.save_userpref(); print('ADDONS_ENABLED_OK')"
    $out = & $ExePath --background --python-expr $pyExpr 2>&1 | Out-String
    if ($out -match "ADDONS_ENABLED_OK") {
        & $LogFn "Add-ons actives et preferences Blender enregistrees."
    }
    else {
        & $LogFn "AVERTISSEMENT : activation automatique non confirmee. Verifie Edit > Preferences > Add-ons dans Blender."
    }
}

# --- Mode silencieux (CLI) ---
if ($Silent) {
    $log = { param($m) Write-Host "[Install] $m" }
    if (-not $SkipHS2) {
        if (-not (Test-Hs2Folder $Hs2Dir)) {
            throw "Dossier HS2 invalide (HoneySelect2.exe / StudioNEOV2.exe introuvable) : $Hs2Dir"
        }
        $st = Get-BepInExStatus $Hs2Dir
        & $log $st.Message
        if (-not $st.Compatible) {
            if ($InstallBepInEx) {
                Install-BepInExAuto $Hs2Dir $log
                $st = Get-BepInExStatus $Hs2Dir
                if (-not $st.Compatible) { throw "BepInEx toujours incompatible apres installation : $($st.Message)" }
            }
            else {
                throw "BepInEx manquant ou incompatible. Relance avec -InstallBepInEx ou installe BepInEx >= $MIN_BEPINEX_VERSION (5.x x64)."
            }
        }
        Deploy-Hs2Plugin $Hs2Dir $log
    }
    if (-not $SkipBlender) {
        if ([string]::IsNullOrWhiteSpace($BlenderExe)) { $BlenderExe = Find-DefaultBlenderExe }
        Deploy-BlenderAddons $BlenderExe $log
    }
    & $log "Package Unity pret : $UnityPkgPath"
    & $log "Installation terminee."
    exit 0
}

# --- Mode Interface Graphique (WinForms) ---
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = "Installateur HS2 -> Blender -> Unity"
$form.Size = New-Object System.Drawing.Size(680, 560)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false
$form.Font = New-Object System.Drawing.Font("Segoe UI", 9.5)

$lblTitle = New-Object System.Windows.Forms.Label
$lblTitle.Text = "Deploiement du pipeline HS2 -> Blender -> Unity"
$lblTitle.Font = New-Object System.Drawing.Font("Segoe UI", 12, [System.Drawing.FontStyle]::Bold)
$lblTitle.Location = New-Object System.Drawing.Point(16, 14)
$lblTitle.AutoSize = $true
$form.Controls.Add($lblTitle)

# --- Groupe HS2 ---
$grpHs2 = New-Object System.Windows.Forms.GroupBox
$grpHs2.Text = "1. Honey Select 2 (Plugin BepInEx HS22Blender)"
$grpHs2.Location = New-Object System.Drawing.Point(16, 50)
$grpHs2.Size = New-Object System.Drawing.Size(632, 130)
$form.Controls.Add($grpHs2)

$chkHs2 = New-Object System.Windows.Forms.CheckBox
$chkHs2.Text = "Deployer le mod HS22Blender.dll dans Honey Select 2"
$chkHs2.Checked = -not $SkipHS2
$chkHs2.Location = New-Object System.Drawing.Point(14, 24)
$chkHs2.AutoSize = $true
$grpHs2.Controls.Add($chkHs2)

$txtHs2 = New-Object System.Windows.Forms.TextBox
$txtHs2.Location = New-Object System.Drawing.Point(14, 52)
$txtHs2.Size = New-Object System.Drawing.Size(505, 25)
$txtHs2.Text = if ($Hs2Dir) { $Hs2Dir } else { Find-DefaultHs2Dir }
$grpHs2.Controls.Add($txtHs2)

$btnBrowseHs2 = New-Object System.Windows.Forms.Button
$btnBrowseHs2.Text = "Parcourir..."
$btnBrowseHs2.Location = New-Object System.Drawing.Point(528, 50)
$btnBrowseHs2.Size = New-Object System.Drawing.Size(90, 27)
$grpHs2.Controls.Add($btnBrowseHs2)

$lblBep = New-Object System.Windows.Forms.Label
$lblBep.Location = New-Object System.Drawing.Point(14, 86)
$lblBep.Size = New-Object System.Drawing.Size(604, 36)
$lblBep.Text = "Statut BepInEx : ..."
$grpHs2.Controls.Add($lblBep)

# --- Groupe Blender ---
$grpBlender = New-Object System.Windows.Forms.GroupBox
$grpBlender.Text = "2. Blender (Add-ons Importer & Unity Exporter)"
$grpBlender.Location = New-Object System.Drawing.Point(16, 190)
$grpBlender.Size = New-Object System.Drawing.Size(632, 95)
$form.Controls.Add($grpBlender)

$chkBlender = New-Object System.Windows.Forms.CheckBox
$chkBlender.Text = "Installer et activer les add-ons dans Blender"
$chkBlender.Checked = -not $SkipBlender
$chkBlender.Location = New-Object System.Drawing.Point(14, 24)
$chkBlender.AutoSize = $true
$grpBlender.Controls.Add($chkBlender)

$txtBlender = New-Object System.Windows.Forms.TextBox
$txtBlender.Location = New-Object System.Drawing.Point(14, 54)
$txtBlender.Size = New-Object System.Drawing.Size(505, 25)
$txtBlender.Text = if ($BlenderExe) { $BlenderExe } else { Find-DefaultBlenderExe }
$grpBlender.Controls.Add($txtBlender)

$btnBrowseBlender = New-Object System.Windows.Forms.Button
$btnBrowseBlender.Text = "Parcourir..."
$btnBrowseBlender.Location = New-Object System.Drawing.Point(528, 52)
$btnBrowseBlender.Size = New-Object System.Drawing.Size(90, 27)
$grpBlender.Controls.Add($btnBrowseBlender)

# --- Groupe Unity ---
$grpUnity = New-Object System.Windows.Forms.GroupBox
$grpUnity.Text = "3. Package Unity (HS2_Character_Importer.unitypackage)"
$grpUnity.Location = New-Object System.Drawing.Point(16, 294)
$grpUnity.Size = New-Object System.Drawing.Size(632, 62)
$form.Controls.Add($grpUnity)

$lblUnity = New-Object System.Windows.Forms.Label
$lblUnity.Text = "Glisse-depose HS2_Character_Importer.unitypackage dans ton projet Unity URP."
$lblUnity.Location = New-Object System.Drawing.Point(14, 26)
$lblUnity.Size = New-Object System.Drawing.Size(445, 24)
$grpUnity.Controls.Add($lblUnity)

$btnOpenPkg = New-Object System.Windows.Forms.Button
$btnOpenPkg.Text = "Afficher le .unitypackage"
$btnOpenPkg.Location = New-Object System.Drawing.Point(464, 21)
$btnOpenPkg.Size = New-Object System.Drawing.Size(154, 28)
$grpUnity.Controls.Add($btnOpenPkg)

# --- Journal ---
$txtLog = New-Object System.Windows.Forms.TextBox
$txtLog.Multiline = $true
$txtLog.ReadOnly = $true
$txtLog.ScrollBars = "Vertical"
$txtLog.Font = New-Object System.Drawing.Font("Consolas", 8.5)
$txtLog.Location = New-Object System.Drawing.Point(16, 366)
$txtLog.Size = New-Object System.Drawing.Size(632, 102)
$form.Controls.Add($txtLog)

# --- Boutons bas ---
$btnInstall = New-Object System.Windows.Forms.Button
$btnInstall.Text = "Installer"
$btnInstall.Font = New-Object System.Drawing.Font("Segoe UI", 10, [System.Drawing.FontStyle]::Bold)
$btnInstall.Location = New-Object System.Drawing.Point(440, 478)
$btnInstall.Size = New-Object System.Drawing.Size(120, 34)
$form.Controls.Add($btnInstall)

$btnClose = New-Object System.Windows.Forms.Button
$btnClose.Text = "Fermer"
$btnClose.Location = New-Object System.Drawing.Point(568, 478)
$btnClose.Size = New-Object System.Drawing.Size(80, 34)
$form.Controls.Add($btnClose)

$appendLog = {
    param($msg)
    $txtLog.AppendText("$msg`r`n")
    [System.Windows.Forms.Application]::DoEvents()
}

$refreshBepStatus = {
    $d = $txtHs2.Text.Trim()
    if ([string]::IsNullOrWhiteSpace($d)) {
        $lblBep.ForeColor = [System.Drawing.Color]::DimGray
        $lblBep.Text = "Selectionne le dossier d'installation de Honey Select 2."
        return
    }
    if (-not (Test-Hs2Folder $d)) {
        $lblBep.ForeColor = [System.Drawing.Color]::DarkOrange
        $lblBep.Text = "Attention : HoneySelect2.exe / StudioNEOV2.exe non trouve dans ce dossier."
        return
    }
    $st = Get-BepInExStatus $d
    if ($st.Compatible) {
        $lblBep.ForeColor = [System.Drawing.Color]::DarkGreen
        $lblBep.Text = "[OK] " + $st.Message
    }
    else {
        $lblBep.ForeColor = [System.Drawing.Color]::Firebrick
        $lblBep.Text = "[REQUIS] " + $st.Message
    }
}

$txtHs2.Add_TextChanged($refreshBepStatus)
& $refreshBepStatus

$btnBrowseHs2.Add_Click({
    $fbd = New-Object System.Windows.Forms.FolderBrowserDialog
    $fbd.Description = "Choisis le dossier racine de Honey Select 2 (contenant HoneySelect2.exe)"
    if (Test-Path $txtHs2.Text) { $fbd.SelectedPath = $txtHs2.Text }
    if ($fbd.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $txtHs2.Text = $fbd.SelectedPath
    }
})

$btnBrowseBlender.Add_Click({
    $ofd = New-Object System.Windows.Forms.OpenFileDialog
    $ofd.Title = "Selectionne blender.exe"
    $ofd.Filter = "Blender (blender.exe)|blender.exe|Executables (*.exe)|*.exe"
    if (Test-Path $txtBlender.Text) { $ofd.InitialDirectory = Split-Path -Parent $txtBlender.Text }
    if ($ofd.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $txtBlender.Text = $ofd.FileName
    }
})

$btnOpenPkg.Add_Click({
    if (Test-Path $UnityPkgPath) {
        Start-Process explorer.exe -ArgumentList "/select,`"$UnityPkgPath`""
    }
    else {
        [System.Windows.Forms.MessageBox]::Show("Fichier introuvable : $UnityPkgPath", "Package Unity", "OK", "Warning") | Out-Null
    }
})

$btnClose.Add_Click({ $form.Close() })

$btnInstall.Add_Click({
    $btnInstall.Enabled = $false
    $txtLog.Clear()
    try {
        if ($chkHs2.Checked) {
            $d = $txtHs2.Text.Trim()
            if (-not (Test-Hs2Folder $d)) {
                throw "Le dossier HS2 est invalide (HoneySelect2.exe / StudioNEOV2.exe introuvable)."
            }
            $st = Get-BepInExStatus $d
            & $appendLog $st.Message
            if (-not $st.Compatible) {
                $q = "$($st.Message)`n`nVoulez-vous telecharger et installer automatiquement BepInEx $BEPINEX_REC_VERSION (x64) dans ce dossier HS2 ?`n`n- Oui : telecharger et installer automatiquement`n- Non : ouvrir la page officielle BepInEx dans le navigateur et annuler`n- Annuler : annuler l'installation HS2"
                $ans = [System.Windows.Forms.MessageBox]::Show($q, "BepInEx requis (>= $MIN_BEPINEX_VERSION)", "YesNoCancel", "Warning")
                if ($ans -eq [System.Windows.Forms.DialogResult]::Yes) {
                    Install-BepInExAuto $d $appendLog
                    & $refreshBepStatus
                    $st = Get-BepInExStatus $d
                    if (-not $st.Compatible) {
                        throw "BepInEx n'est toujours pas valide apres installation : $($st.Message)"
                    }
                }
                elseif ($ans -eq [System.Windows.Forms.DialogResult]::No) {
                    Start-Process $BEPINEX_PAGE_URL
                    & $appendLog "Page officielle BepInEx ouverte. Installe BepInEx 5.4.x x64 puis relance l'installateur."
                    return
                }
                else {
                    & $appendLog "Installation HS2 annulee par l'utilisateur."
                    return
                }
            }
            Deploy-Hs2Plugin $d $appendLog
        }

        if ($chkBlender.Checked) {
            $b = $txtBlender.Text.Trim()
            Deploy-BlenderAddons $b $appendLog
        }

        & $appendLog "----------------------------------------"
        & $appendLog "Installation terminee avec succes !"
        & $appendLog "Pour Unity : importe $UnityPkgPath dans ton projet URP."
        [System.Windows.Forms.MessageBox]::Show("Installation terminee avec succes !`n`nIl ne reste plus qu'a importer HS2_Character_Importer.unitypackage dans ton projet Unity.", "Installation reussie", "OK", "Information") | Out-Null
    }
    catch {
        & $appendLog "ERREUR : $($_.Exception.Message)"
        [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, "Erreur d'installation", "OK", "Error") | Out-Null
    }
    finally {
        $btnInstall.Enabled = $true
        & $refreshBepStatus
    }
})

[void]$form.ShowDialog()
