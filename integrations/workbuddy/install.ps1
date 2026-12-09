#Requires -Version 7.4
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
function Test-JsonEntry($actual, $expected) {
    $left = [System.Text.Json.Nodes.JsonNode]::Parse((ConvertTo-Json $actual -Depth 100))
    $right = [System.Text.Json.Nodes.JsonNode]::Parse((ConvertTo-Json $expected -Depth 100))
    return [System.Text.Json.Nodes.JsonNode]::DeepEquals($left, $right)
}
$root = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$imageExe = (Get-Item -LiteralPath "$root/.venv/Scripts/openai-image-mcp.exe").FullName
$python = (Get-Item -LiteralPath "$root/.venv/Scripts/python.exe").FullName
$settings = (Get-Item -LiteralPath "$root/integrations/antigravity-settings/server.py").FullName
$localData = [Environment]::GetFolderPath('LocalApplicationData')
$folder = $env:WORKBUDDY_CONFIG_DIR
if (!$folder) {
    $name = $env:WORKBUDDY_DATA_FOLDER_NAME
    if (!$name) { $name = '.workbuddy' }
    $folder = Join-Path ([Environment]::GetFolderPath('UserProfile')) $name
}
$dest = Join-Path (Get-Item -LiteralPath $folder).FullName 'mcp.json'
$entries = [ordered]@{
    'openai-images' = @{type='stdio'; command=$imageExe; args=@('--client','workbuddy'); env=@{LOCALAPPDATA=$localData}}
    'openai-image-settings' = @{type='stdio'; command=$python; args=@('-I','-B',$settings,'--surface','workbuddy')}
}
$before = if ([IO.File]::Exists($dest)) { [IO.File]::ReadAllText($dest) }
$config = if ($null -ne $before) { ConvertFrom-Json -InputObject $before -AsHashtable } else { @{} }
if ($config -isnot [System.Collections.IDictionary]) { throw 'Unexpected WorkBuddy configuration.' }
if (!$config.Contains('mcpServers')) { $config['mcpServers'] = @{} }
$servers = $config['mcpServers']
if ($servers -isnot [System.Collections.IDictionary]) { throw 'Unexpected mcpServers format.' }
$changed = $false
foreach ($id in $entries.Keys) {
    if ($servers.Contains($id)) {
        if (!(Test-JsonEntry $servers[$id] $entries[$id])) { throw "Existing connector has another configuration: $id" }
    } else {
        $servers[$id] = $entries[$id]
        $changed = $true
    }
}
if ($changed) {
    $temp = "$dest.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($temp, (ConvertTo-Json $config -Depth 100), [Text.UTF8Encoding]::new($false))
        if ($null -eq $before) { [IO.File]::Move($temp, $dest) }
        else {
            if ([IO.File]::ReadAllText($dest) -cne $before) { throw 'WorkBuddy configuration changed during installation.' }
            [IO.File]::Replace($temp, $dest, $null)
        }
    } finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
}
$target = (Get-Item -LiteralPath "$PSScriptRoot/Open Image Settings.cmd").FullName
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'WorkBuddy 图像设置.lnk'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
if ((Test-Path -LiteralPath $shortcut) -and $link.TargetPath -ne $target) { throw 'Start menu shortcut name already in use.' }
if (!(Test-Path -LiteralPath $shortcut)) {
    $link.TargetPath = $target
    $link.WorkingDirectory = $root
    $link.Save()
}
Write-Output "WorkBuddy configuration: $dest"
Write-Output "Settings shortcut: $shortcut"
