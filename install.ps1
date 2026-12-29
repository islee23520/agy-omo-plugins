param(
    [switch]$Check,
    [string]$Profile = "",
    [switch]$Lite,
    [string]$TargetHome = "",
    [switch]$NoFleet,
    [switch]$NoFullPermissions,
    [switch]$NoDefaultAgent,
    [switch]$WithOmo,
    [switch]$NoOmo
)

$ErrorActionPreference = "Stop"

$Repo = if ($env:AGY_OMO_REPO) { $env:AGY_OMO_REPO } else { "islee23520/agy-omo-plugins" }
$Branch = if ($env:AGY_OMO_BRANCH) { $env:AGY_OMO_BRANCH } else { "main" }
$InstallDir = if ($env:AGY_OMO_DIR) { $env:AGY_OMO_DIR } else { Join-Path $env:USERPROFILE ".agy-omo" }

if ($Check) {
    $localInstaller = if ($PSScriptRoot) { Join-Path $PSScriptRoot "install.py" } else { "" }
    $checkArgs = @("--check")
    if ($TargetHome) { $checkArgs += @("--target-home", $TargetHome) }
    if ($localInstaller -and (Test-Path $localInstaller)) {
        python $localInstaller @checkArgs
        exit $LASTEXITCODE
    }
    $cachedInstaller = Join-Path $InstallDir "install.py"
    if (Test-Path $cachedInstaller) {
        python $cachedInstaller @checkArgs
        exit $LASTEXITCODE
    }
    python -c "import json, platform, shutil, sys; ok = sys.version_info >= (3, 8); print(json.dumps({'ok': ok, 'standalone': True, 'python_version': platform.python_version(), 'agy': bool(shutil.which('agy')), 'codex': bool(shutil.which('codex')), 'claude': bool(shutil.which('claude')), 'omo': bool(shutil.which('omo')), 'hc': bool(shutil.which('hc'))}, indent=2)); sys.exit(0 if ok else 1)"
    exit $LASTEXITCODE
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
if ($NoFullPermissions) { $pyArgs += "--no-full-permissions" }
elseif (-not $NoDefaultAgent) { $pyArgs += "--with-full-permissions" }
if ($NoDefaultAgent) { $pyArgs += "--no-default-agent" }
if ($NoFleet) { $pyArgs += "--no-fleet" }
if ($WithOmo) { $pyArgs += "--with-omo" }
if ($NoOmo) { $pyArgs += "--no-omo" }
if ($Lite) { $pyArgs += "--lite" }
if ($Profile) { $pyArgs += @("--profile", $Profile) }
if ($TargetHome) { $pyArgs += @("--target-home", $TargetHome) }

python @pyArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[agy-omo install] Done! Run: agy-omo status (or agy-omo)"
