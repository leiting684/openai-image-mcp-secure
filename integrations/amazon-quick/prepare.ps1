param([switch]$Preview)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$python = (Get-Item -LiteralPath "$root/.venv/Scripts/python.exe").FullName
$server = (Get-Item -LiteralPath "$root/integrations/antigravity-settings/server.py").FullName
$surface = if ($Preview) { 'quick-preview' } else { 'quick' }
$name = if ($Preview) { 'image-settings-preview' } else { 'image-settings' }
$servers = @{}
$servers[$name] = @{ transport = 'stdio'; command = $python; args = @('-I', '-B', $server, '--surface', $surface) }
$config = @{ mcpServers = $servers } | ConvertTo-Json -Depth 5
$destination = Join-Path $PSScriptRoot "$name.local.json"
[IO.File]::WriteAllText($destination, $config, [Text.UTF8Encoding]::new($false))
Write-Output $destination
