# Explicitly authorized WSL prerequisites only. Never restarts Windows, installs
# a distro, changes firewall rules, or imports an unverified digital-human image.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root 'runtime\wsl-setup'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$resultPath = Join-Path $out 'state.json'
$result = [ordered]@{state='checking'; automaticRestart=$false; features=@(); error=''}
function Save-State { $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $resultPath -Encoding UTF8 }
try {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Administrator confirmation is required to enable WSL Windows features.'
    }
    $result.state = 'enabling_features'; Save-State
    $restart = $false
    foreach ($name in @('Microsoft-Windows-Subsystem-Linux','VirtualMachinePlatform')) {
        $before = Get-WindowsOptionalFeature -Online -FeatureName $name
        if ($before.State -eq 'EnablePending') { $restart = $true }
        if ($before.State -notin @('Enabled','EnablePending')) {
            $enabled = Enable-WindowsOptionalFeature -Online -FeatureName $name -All -NoRestart
            $restart = $restart -or [bool]$enabled.RestartNeeded
        }
        $after = Get-WindowsOptionalFeature -Online -FeatureName $name
        $result.features += [ordered]@{name=$name; before=[string]$before.State; after=[string]$after.State}
        if ($after.State -eq 'EnablePending') { $restart = $true }
        Save-State
    }
    $result.state = if ($restart) {'features_enabled_restart_pending'} else {'features_enabled'}
    $result.restartRequired = $restart
    $result.note = 'Features only; WSL package/kernel, restart and engine import still require verification.'
    Save-State
    exit 0
} catch {
    $result.state = 'error'; $result.error = $_.Exception.Message; Save-State
    exit 1
}
