param(
    [string]$ProfilePatch = (Join-Path $env:USERPROFILE '.dsh\cordis.patch.yml'),
    [string]$LocalRoot = [Environment]::GetFolderPath('LocalApplicationData')
)
$ErrorActionPreference = 'Stop'
$target = (Get-Item -LiteralPath $ProfilePatch).FullName
$hostEntry = (Get-Item -LiteralPath (Join-Path $PSScriptRoot 'host.mjs')).FullName
$moduleUri = ([uri]$hostEntry).AbsoluteUri
if ($LocalRoot -notmatch '^[A-Za-z]:[\\/]' -or $LocalRoot -match "[\r\n]") {
    throw 'LocalRoot must be an absolute local application data path.'
}
$rowId = 'openai-image-mcp-owner-settings'
$original = [IO.File]::ReadAllBytes($target)
$strictUtf8 = [Text.UTF8Encoding]::new($false, $true)
$current = $strictUtf8.GetString($original)
if ($current -match "(?m)^\s*-\s+id:\s*['`"]?$rowId['`"]?\s*$") {
    if (!$current.Contains($moduleUri)) { throw "Existing $rowId row points to another installation." }
    Write-Output "Already registered in $target"
    return
}
$newline = if ($current.Contains("`r`n")) { "`r`n" } else { "`n" }
$lines = @('- insert:', "    - id: $rowId", ("      name: '" + $moduleUri.Replace("'", "''") + "'"),
    '      config:', ("        localRoot: '" + $LocalRoot.Replace("'", "''") + "'"))
$addition = $newline + ($lines -join $newline) + $newline
$suffix = $strictUtf8.GetBytes($addition)
$temp = $target + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
$backup = $target + '.' + [Guid]::NewGuid().ToString('N') + '.bak'
try {
    [IO.File]::WriteAllBytes($temp, [byte[]]($original + $suffix))
    if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($target)) -cne [Convert]::ToBase64String($original)) {
        throw 'The profile changed while preparing registration. Run the installer again.'
    }
    [IO.File]::Replace($temp, $target, $backup)
    Write-Output "Registered in $target"
    Write-Output "Previous profile saved to $backup"
}
finally {
    if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
}
