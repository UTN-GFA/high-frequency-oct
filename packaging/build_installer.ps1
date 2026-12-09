<#
.SYNOPSIS
    Compiles hfoct with Nuitka and builds the Windows installer with Inno Setup.

.DESCRIPTION
    Mirrors .github/workflows/build-installer.yml locally on Windows:
      1. Verifies Inno Setup (ISCC.exe) is available.
      2. Ensures Nuitka is installed in the uv environment and compiles
         packaging/entrypoint.py in --standalone mode.
      3. Smoke-tests dist/entrypoint.dist/hfoct.exe (--version and --smoke-test).
      4. Builds dist/hfoct-<version>-setup.exe with Inno Setup.

.PARAMETER SystemCerts
    Pass --system-certs to uv (needed on PCs with antivirus/corporate SSL proxies).

.PARAMETER SkipCompile
    Reuse the existing dist/entrypoint.dist folder without running Nuitka again.

.PARAMETER SkipSmokeTest
    Skip running --version and --smoke-test on the compiled executable.

.EXAMPLE
    .\packaging\build_installer.ps1 -SystemCerts

.EXAMPLE
    .\packaging\build_installer.ps1 -SystemCerts -SkipCompile -SkipSmokeTest
#>
[CmdletBinding()]
param(
    [switch]$SystemCerts,
    [switch]$SkipCompile,
    [switch]$SkipSmokeTest
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot
try {
    $UvCertArgs = @()
    if ($SystemCerts) {
        $UvCertArgs = @("--system-certs")
    }

    # 1. Locate Inno Setup compiler early so we don't fail after a long Nuitka build.
    $IsccPath = $null
    $isccCmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($isccCmd) {
        $IsccPath = $isccCmd.Source
    } else {
        $candidates = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        )
        foreach ($candidate in $candidates) {
            if (Test-Path $candidate) {
                $IsccPath = $candidate
                break
            }
        }
    }

    if (-not $IsccPath) {
        Write-Error (
            "No se encontro Inno Setup (ISCC.exe). " +
            "Instalalo con: winget install JRSoftware.InnoSetup"
        )
        exit 1
    }
    Write-Host "Inno Setup: $IsccPath"

    # 2. Read application version.
    $version = (& uv run @UvCertArgs python -c "from hfoct import __version__; print(__version__)").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $version) {
        Write-Error "No se pudo leer hfoct.__version__."
        exit 1
    }
    Write-Host "Version de hfoct: $version"

    # 3. Compile standalone executable with Nuitka.
    if (-not $SkipCompile) {
        & uv run @UvCertArgs python -c "import nuitka" 2>$null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Instalando Nuitka y ordered-set en el entorno uv..."
            & uv pip install @UvCertArgs --upgrade nuitka ordered-set
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }

        Write-Host "Compilando hfoct $version con Nuitka (puede tardar varios minutos)..."
        & uv run @UvCertArgs python -m nuitka `
            --standalone `
            --lto=no `
            --assume-yes-for-downloads `
            --enable-plugin=pyside6 `
            --windows-console-mode=attach `
            --include-package=hfoct `
            --include-package-data=hfoct `
            --include-package=pylablib.devices.IMAQ `
            --nofollow-import-to=matplotlib,xarray,scipy.integrate,scipy.stats,spyder_kernels,pytest,IPython,tkinter `
            --output-dir=dist `
            --output-filename=hfoct.exe `
            --company-name="high-frequency-oct" `
            --product-name="hfoct" `
            --file-version="$version" `
            --product-version="$version" `
            --file-description="OCT spectrometer control and real-time signal visualization" `
            packaging/entrypoint.py
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Host "Omitiendo compilacion Nuitka (-SkipCompile); usando dist\entrypoint.dist."
    }

    $ExePath = Join-Path $RepoRoot "dist\entrypoint.dist\hfoct.exe"
    if (-not (Test-Path $ExePath)) {
        Write-Error "No se encontro $ExePath."
        exit 1
    }

    function Read-TrimmedFile([string]$Path) {
        if (-not (Test-Path $Path)) { return "" }
        $raw = Get-Content $Path -Raw
        if ($null -eq $raw) { return "" }
        return $raw.Trim()
    }

    # 4. Smoke test compiled executable.
    if (-not $SkipSmokeTest) {
        $CalPath = Join-Path $RepoRoot "dist\entrypoint.dist\hfoct\spectrometer\data\default_calibration.json"
        if (-not (Test-Path $CalPath)) {
            Write-Error "Falta el archivo de datos empaquetado: $CalPath"
            exit 1
        }

        Write-Host "Ejecutando prueba de --version..."
        $verOut = Join-Path $RepoRoot "dist\ver.txt"
        $verErr = Join-Path $RepoRoot "dist\ver_err.txt"
        $p = Start-Process -FilePath $ExePath `
            -ArgumentList "--version" `
            -RedirectStandardOutput $verOut `
            -RedirectStandardError $verErr `
            -Wait -PassThru
        $out = Read-TrimmedFile $verOut
        $err = Read-TrimmedFile $verErr
        Remove-Item $verOut, $verErr -ErrorAction SilentlyContinue
        Write-Host "  ExitCode=$($p.ExitCode)"
        if ($out) { Write-Host "  Output=$out" }
        if ($err) { Write-Host "  Stderr=$err" }
        if ($p.ExitCode -ne 0) {
            Write-Error "Fallo la prueba de --version (ExitCode=$($p.ExitCode))."
            exit 1
        }
        if ($out -and $out -notmatch [regex]::Escape($version)) {
            Write-Error "Salida inesperada de --version (esperado '$version', obtenido '$out')."
            exit 1
        }

        Write-Host "Ejecutando --smoke-test (imports + calibracion + IMAQ)..."
        $smokeOut = Join-Path $RepoRoot "dist\smoke.txt"
        $smokeErr = Join-Path $RepoRoot "dist\smoke_err.txt"
        $smokeReport = Join-Path $RepoRoot "dist\smoke_report.txt"
        Remove-Item $smokeReport -ErrorAction SilentlyContinue
        $prevSmokeEnv = $env:HFOCT_SMOKE_OUT
        $env:HFOCT_SMOKE_OUT = $smokeReport
        try {
            $s = Start-Process -FilePath $ExePath `
                -ArgumentList "--smoke-test" `
                -RedirectStandardOutput $smokeOut `
                -RedirectStandardError $smokeErr `
                -Wait -PassThru
        } finally {
            if ($null -eq $prevSmokeEnv) {
                Remove-Item Env:HFOCT_SMOKE_OUT -ErrorAction SilentlyContinue
            } else {
                $env:HFOCT_SMOKE_OUT = $prevSmokeEnv
            }
        }
        $report = Read-TrimmedFile $smokeReport
        $sout = Read-TrimmedFile $smokeOut
        $serr = Read-TrimmedFile $smokeErr
        Remove-Item $smokeOut, $smokeErr, $smokeReport -ErrorAction SilentlyContinue
        $combined = if ($report) { $report } else { $sout }
        Write-Host "  ExitCode=$($s.ExitCode)"
        if ($combined) { Write-Host "  $combined" }
        if ($serr) { Write-Host "  $serr" }
        if ($s.ExitCode -ne 0) {
            Write-Error "Fallo --smoke-test en el ejecutable compilado (ExitCode=$($s.ExitCode))."
            exit 1
        }
        if ($combined -and $combined -notmatch "smoke-test ok") {
            Write-Error "Salida inesperada de --smoke-test: $combined"
            exit 1
        }
    }

    # 5. Build Windows installer with Inno Setup.
    Write-Host "Generando instalador con Inno Setup..."
    & $IsccPath `
        "/DMyAppVersion=$version" `
        "/DDistDir=..\dist\entrypoint.dist" `
        packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $InstallerPath = Join-Path $RepoRoot "dist\hfoct-$version-setup.exe"
    if (Test-Path $InstallerPath) {
        $sizeMb = (Get-Item $InstallerPath).Length / 1MB
        Write-Host ("Instalador listo: {0} ({1:N1} MB)" -f $InstallerPath, $sizeMb)
    }
} finally {
    Pop-Location
}
