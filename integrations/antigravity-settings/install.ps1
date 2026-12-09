param(
    [string]$AgyPath = 'agy',
    [switch]$ValidateOnly
)
$ErrorActionPreference = 'Stop'
$cli = (Get-Command $AgyPath -CommandType Application -ErrorAction Stop).Source
$root = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$python = (Get-Item -LiteralPath "$root/.venv/Scripts/python.exe").FullName
$entry = (Get-Item -LiteralPath "$PSScriptRoot/server.py").FullName
$manifest = Get-Content -Raw -LiteralPath "$PSScriptRoot/plugin.json" | ConvertFrom-Json
$package = Join-Path $PSScriptRoot 'local-package'
$null = New-Item -ItemType Directory -Path $package -Force
Copy-Item -LiteralPath "$PSScriptRoot/plugin.json","$PSScriptRoot/README.md" -Destination $package
# Pin both executable and script to this checkout. No PATH or workspace-relative lookup at runtime.
$config = @{ mcpServers = @{ owner = @{ command = $python; args = @('-I', '-B', $entry) } } }
[IO.File]::WriteAllText((Join-Path $package 'mcp_config.json'), ($config | ConvertTo-Json -Depth 5),
                        [Text.UTF8Encoding]::new($false))
& $cli plugin validate $package --strict
if ($LASTEXITCODE -ne 0) { throw 'Antigravity plugin validation failed.' }
if ($ValidateOnly) { return }
$installed = & $cli plugin list --json
if ($LASTEXITCODE -ne 0) { throw 'Could not check existing plugins.' }
$matchesName = @($installed | ConvertFrom-Json | Where-Object { $_.name -eq $manifest.name })
$existingPath = Join-Path ([Environment]::GetFolderPath('UserProfile')) ".gemini/config/plugins/$($manifest.name)"
if ($matchesName.Count -gt 0 -or (Test-Path -LiteralPath $existingPath)) {
    throw "An existing plugin uses $($manifest.name). Registration stopped before installing."
}
& $cli plugin install $package
if ($LASTEXITCODE -ne 0) { throw 'Antigravity plugin installation failed.' }
$after = & $cli plugin list --json
if ($LASTEXITCODE -ne 0) { throw 'Could not verify plugin registration.' }
$record = @($after | ConvertFrom-Json | Where-Object { $_.name -eq $manifest.name })
if ($record.Count -ne 1 -or !$record[0].enabled) { throw 'Plugin was not registered as enabled.' }
$record | Select-Object name,version,enabled,path,mcpServers
