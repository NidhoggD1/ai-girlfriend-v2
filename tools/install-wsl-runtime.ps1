[CmdletBinding()]
param([switch]$Install)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$folder = Join-Path $root 'runtime\wsl-setup'
$meta = Get-Content -LiteralPath (Join-Path $folder 'microsoft-release.json') -Raw | ConvertFrom-Json
$asset = @($meta.assets | Where-Object { $_.name -match '^wsl\.[0-9.]+\.x64\.msi$' })
if ($asset.Count -ne 1) { throw 'Expected one pinned official x64 WSL MSI asset.' }
$path = (Resolve-Path -LiteralPath (Join-Path $folder $asset[0].name)).Path
if (-not $path.StartsWith($folder+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected installer location.' }
$signature = Get-AuthenticodeSignature -LiteralPath $path
$hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation' -or ('sha256:'+$hash) -ne $asset[0].digest) {
    throw 'Microsoft WSL signature/checksum verification failed; not installed.'
}
if (-not $Install) {
    @{verified=$true;file=$asset[0].name;sha256=$hash;installAttempted=$false} | ConvertTo-Json
    exit 0
}
$state = [ordered]@{state='requesting_administrator_confirmation';automaticRestart=$false;
    source=$meta.html_url;file=$asset[0].name;sha256=$hash;signer=$signature.SignerCertificate.Subject;restartRequired=$false}
$result = Join-Path $folder 'runtime-state.json'
function Save-Result { $state | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $result -Encoding UTF8 }
Save-Result
try {
    $log = Join-Path $folder 'runtime-install.log'
    $process = Start-Process -FilePath msiexec.exe -Verb RunAs -WindowStyle Hidden -Wait -PassThru `
        -ArgumentList @('/i',('"'+$path+'"'),'/qn','/norestart','/L*v',('"'+$log+'"'))
    $state.exitCode = $process.ExitCode
    $state.state = switch ($process.ExitCode) {
        0 {'runtime_installed'}
        3010 {'runtime_installed_restart_pending'}
        default {'runtime_install_failed'}
    }
    $state.restartRequired = $process.ExitCode -eq 3010
    Save-Result
    if ($process.ExitCode -notin @(0,3010)) { exit 1 }
} catch {
    $state.state = if ($_.Exception.NativeErrorCode -eq 1223) {'administrator_confirmation_cancelled'} else {'runtime_install_failed'}
    $state.error = $_.Exception.Message
    Save-Result
    exit 1
}
