<#
.SYNOPSIS
  Tests, packages, syncs v0.9.0 (with tag) to GitHub (swapnilsingh018/periastra-coolops),
  and optionally publishes Periastra CoolOps to PyPI from Windows PowerShell 5.1+.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\periastra-coolops\release_coolops.ps1 -PushGitHub
  powershell -ExecutionPolicy Bypass -File .\periastra-coolops\release_coolops.ps1 -PushGitHub -SkipTests
#>
param(
    [switch]$PushGitHub,
    [switch]$PublishPyPI,
    [switch]$SkipTests,
    [switch]$SkipOriginPush,
    [string]$CoolOpsRepoUrl = "https://github.com/swapnilsingh018/periastra-coolops.git",
    [string]$PythonExe = "C:\Users\swapn\AppData\Local\Programs\Python\Python314\python.exe"
)

# IMPORTANT: Keep Continue in PowerShell 5.1 because git & python unittest write normal progress to stderr.
# We check $LASTEXITCODE explicitly after every native command instead.
$ErrorActionPreference = "Continue"

function Assert-Ok {
    param([string]$StepName)
    if ($LASTEXITCODE -ne 0) {
        throw "FAILED at [$StepName] (exit code $LASTEXITCODE)."
    }
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot

try {
    $Version = (& $PythonExe -c "import sys; sys.path.insert(0, 'periastra-coolops'); import periastra_coolops as c; print(c.__version__)").Trim()
    Assert-Ok "read package version"
    Write-Host "[Periastra CoolOps v$Version Release Pipeline]" -ForegroundColor Yellow

    if (-not $SkipTests) {
        Write-Host "[1/4] Running Periastra CoolOps verification suite..." -ForegroundColor Cyan
        $env:PYTHONPATH = "periastra-coolops"
        & $PythonExe -m unittest discover -s periastra-coolops/tests -v
        Assert-Ok "CoolOps unit tests"
    } else {
        Write-Host "[1/4] Skipping unit tests (-SkipTests)." -ForegroundColor Yellow
    }

    Write-Host "[2/4] Building PEP 427 wheel & PEP 625 sdist..." -ForegroundColor Cyan
    & $PythonExe periastra-coolops/build_dist.py
    Assert-Ok "build_dist.py"

    if ($PushGitHub) {
        if (-not $SkipOriginPush) {
            Write-Host "[3a/4] Pushing monorepo main to origin..." -ForegroundColor Cyan
            git push origin main
            Assert-Ok "git push origin main"
        }

        Write-Host "[3b/4] Syncing v$Version to $CoolOpsRepoUrl (fast-forward, no --force)..." -ForegroundColor Cyan
        $GitName = (git config user.name)
        if (-not $GitName) { $GitName = "Swapnil Kumar Singh" }
        $GitEmail = (git config user.email)
        if (-not $GitEmail) { $GitEmail = "swapnil@swapnilsingh.co.in" }
        $TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("coolops-gh-sync-" + [guid]::NewGuid().ToString("N"))
        git clone $CoolOpsRepoUrl $TmpDir
        Assert-Ok "git clone $CoolOpsRepoUrl (verify repo URL exists and git auth is signed in)"

        try {
            Push-Location $TmpDir

            # Determine active branch (handles empty repos & main/master)
            $Branch = (git symbolic-ref --short HEAD 2>$null)
            if (-not $Branch) { $Branch = "main" }
            $Branch = $Branch.Trim()

            # Remove old files except .git, then copy clean package sources including standalone .github workflows
            Get-ChildItem -Force $TmpDir | Where-Object { $_.Name -ne ".git" } | Remove-Item -Recurse -Force -ErrorAction Stop
            $Src = Join-Path $RepoRoot "periastra-coolops"
            foreach ($Item in @("periastra_coolops", "tests", ".github", "README.md", "pyproject.toml", "build_dist.py")) {
                $SrcPath = Join-Path $Src $Item
                if (Test-Path $SrcPath) {
                    Copy-Item -Path $SrcPath -Destination (Join-Path $TmpDir $Item) -Recurse -Force -ErrorAction Stop
                }
            }
            Get-ChildItem -Path $TmpDir -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

            # Ensure clean .gitignore inside standalone repo
            Set-Content -Path (Join-Path $TmpDir ".gitignore") -Value "__pycache__/`n*.pyc`ndist/`nbuild/`n*.egg-info/`n.venv/`n" -Encoding Ascii

            git config user.name $GitName.Trim()
            git config user.email $GitEmail.Trim()

            git add -A
            Assert-Ok "git add -A"

            $Diff = git status --porcelain
            if ($Diff) {
                git commit -m "Release Periastra CoolOps v$Version (Stage 1-6 software, OpenFOAM Stage 2b batch, Stage 3 shadow deploy kit, 34/34 tests)"
                Assert-Ok "git commit v$Version"
            } else {
                Write-Host "Standalone repository already matches v$Version." -ForegroundColor Green
            }

            git push origin ("HEAD:" + $Branch)
            Assert-Ok ("git push origin HEAD:" + $Branch)

            $TagExists = (git tag -l ("v" + $Version))
            if (-not $TagExists) {
                git tag -a ("v" + $Version) -m ("Periastra CoolOps v" + $Version)
                Assert-Ok ("git tag v" + $Version)
            }
            git push origin ("v" + $Version)
            Assert-Ok ("git push origin v" + $Version)

            Write-Host "SUCCESS: Updated $CoolOpsRepoUrl (branch $Branch + tag v$Version)." -ForegroundColor Green
        } finally {
            Pop-Location
            Remove-Item -Recurse -Force $TmpDir -ErrorAction SilentlyContinue
        }
    } else {
        Write-Host "[3/4] Skipping GitHub mirror (pass -PushGitHub to push)." -ForegroundColor Yellow
    }

    if ($PublishPyPI) {
        Write-Host "[4/4] Uploading wheel & sdist to PyPI (--skip-existing)..." -ForegroundColor Cyan
        & $PythonExe -m pip install --upgrade twine
        Assert-Ok "pip install twine"
        if ($env:TWINE_PASSWORD) {
            & $PythonExe -m twine upload --verbose --skip-existing -u __token__ -p $env:TWINE_PASSWORD periastra-coolops/dist/*
        } else {
            $Tok = (Read-Host "Paste PyPI API token (pypi-...)").Trim()
            & $PythonExe -m twine upload --verbose --skip-existing -u __token__ -p $Tok periastra-coolops/dist/*
        }
        Assert-Ok "twine upload"
    } else {
        Write-Host "[4/4] Skipping PyPI upload (pass -PublishPyPI to publish)." -ForegroundColor Yellow
    }
} finally {
    Pop-Location
}
