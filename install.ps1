param(
    [switch]$InstallOmo,
    [switch]$UpgradeOmo,
    [switch]$Check,
    [switch]$NoFullPermissions,
    [switch]$NoDefaultAgent
)

$ErrorActionPreference = "Stop"

$Repo = if ($env:AGY_OMO_REPO) { $env:AGY_OMO_REPO } else { "islee23520/agy-omo-plugins" }
$Branch = if ($env:AGY_OMO_BRANCH) { $env:AGY_OMO_BRANCH } else { "main" }
$InstallDir = if ($env:AGY_OMO_DIR) { $env:AGY_OMO_DIR } else { Join-Path $env:USERPROFILE ".agy-omo" }

$OmoRoot = if ($env:OMO_AI_ROOT) { $env:OMO_AI_ROOT } else { Join-Path $env:USERPROFILE ".bun\install\global\node_modules\omo-ai" }
$OmoPkg = Join-Path $OmoRoot "package.json"

function Ensure-Bun {
    $bunCmd = Get-Command bun -ErrorAction SilentlyContinue
    if ($bunCmd) { return $bunCmd.Source }
    $localBun = Join-Path $env:USERPROFILE ".bun\bin\bun.exe"
    if (Test-Path $localBun) { return $localBun }
    Write-Host "[agy-omo install] Bun not found; installing Bun..."
    Invoke-RestMethod https://bun.sh/install.ps1 | Invoke-Expression
    $env:PATH = "$(Join-Path $env:USERPROFILE '.bun\bin');$env:PATH"
    return (Join-Path $env:USERPROFILE ".bun\bin\bun.exe")
}

if (-not (Test-Path $OmoPkg)) {
    if ($InstallOmo -or $UpgradeOmo) {
        $bunBin = Ensure-Bun
        Write-Host "[agy-omo install] Installing omo.dev (omo-ai) globally via bun..."
        & $bunBin add -g omo-ai@latest
        if ($LASTEXITCODE -ne 0) { throw "bun add -g omo-ai@latest failed" }
    } elseif (-not $Check) {
        Write-Error "[agy-omo install] omo.dev (omo-ai) is required at $OmoPkg. Install via `irm https://omo.dev/install.ps1 | iex` or re-run with -InstallOmo."
        exit 2
    }
}

if (Test-Path (Join-Path $InstallDir ".git")) {
    git -C $InstallDir fetch origin $Branch
    git -C $InstallDir pull --ff-only origin $Branch
} else {
    $ghCmd = Get-Command gh -ErrorAction SilentlyContinue
    if ($ghCmd) {
        gh auth status *> $null
        if ($LASTEXITCODE -eq 0) {
            gh repo clone $Repo $InstallDir -- --branch $Branch --depth 1
        }
    }
    if (-not (Test-Path (Join-Path $InstallDir ".git"))) {
        try {
            git clone --branch $Branch --depth 1 "git@github.com:$Repo.git" $InstallDir
        } catch {
            git clone --branch $Branch --depth 1 "https://github.com/$Repo.git" $InstallDir
        }
    }
}

$pyArgs = @((Join-Path $InstallDir "install.py"), "--with-hc-templates", "--with-statusline", "--install-cli")
if (-not $NoFullPermissions) { $pyArgs += "--with-full-permissions" }
if ($NoDefaultAgent) { $pyArgs += "--no-default-agent" }
if ($Check) { $pyArgs += "--check" }
if ($InstallOmo) { $pyArgs += "--install-omo" }
if ($UpgradeOmo) { $pyArgs += "--upgrade-omo" }

python @pyArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[agy-omo install] Done! Run: agy-omo status (or agy-omo)"
