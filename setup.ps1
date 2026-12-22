<#
  Set up AutoSaarthi on this computer, in one go. Safe to run again: each step
  skips what is already done, and nothing you set in .env is overwritten.

  Before running, install and start: Python 3.11+, Node.js 20+, Docker Desktop
  (running, with the whale icon steady).

  Run from the project folder, in PowerShell:
      powershell -ExecutionPolicy Bypass -File .\setup.ps1

  Options:
      -SkipPhone    do not install the phone app's packages
      -SkipModels   do not train the prediction models (the backend health check
                    then reports them missing)
      -HybridModels also set up scoring for replayed real cars: downloads the
                    carOBD drives (about 92 MB, from GitHub) and trains the
                    model on them (5 to 20 minutes)

  It does, in order:
      1. Python packages, in .venv
      2. the web app's and the phone app's packages
      3. .env: made from .env.example if missing, with generated secrets
      4. the database and message broker (Docker)
      5. the database: filled with the demo data if empty, otherwise brought up
         to date (new tables) and given fresh service slots
      6. the prediction models, if they are not trained yet
#>
param([switch]$SkipPhone, [switch]$SkipModels, [switch]$HybridModels)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Step([string]$message) { Write-Host "`n== $message" -ForegroundColor Cyan }

function Need([string]$command, [string]$hint) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
        throw "'$command' was not found. $hint"
    }
}

# Run a program; stop the whole setup if it fails.
function Run([string]$exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "This step failed: $exe $($arguments -join ' ')" }
}

$onWindows = $env:OS -eq 'Windows_NT'
$venvPython = if ($onWindows) { Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
              else { Join-Path $PSScriptRoot '.venv/bin/python' }

Step 'Checking the tools are installed'
Need 'python' 'Install Python 3.11 or newer from python.org, ticking "Add python.exe to PATH".'
Need 'npm' 'Install Node.js 20 or newer (LTS) from nodejs.org.'
Need 'docker' 'Install Docker Desktop and start it.'
& docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker is installed but not running. Start Docker Desktop, wait until it says it is running, and run this again.' }
Write-Host 'Python, Node and Docker found.'

Step '1/6 Python packages (first time: several minutes)'
if (-not (Test-Path $venvPython)) { Run 'python' @('-m', 'venv', '.venv') }
Run $venvPython @('-m', 'pip', 'install', '--quiet', '--upgrade', 'pip')
Run $venvPython @('-m', 'pip', 'install', '--quiet', '-r', 'requirements.txt')

Step '2/6 Web app and phone app packages'
Run 'npm' @('install', '--no-audit', '--no-fund')
if (-not $SkipPhone) {
    # From inside mobile, not with "npm --prefix mobile": on Windows that also adds
    # this whole project to mobile/package.json as a dependency. --no-save keeps
    # Node 20's npm from rewriting mobile/package-lock.json.
    Push-Location mobile
    try { Run 'npm' @('install', '--no-save', '--no-audit', '--no-fund') } finally { Pop-Location }
}

Step '3/6 Settings file (.env)'
Run $venvPython @('scripts/setup_env.py')

Step '4/6 Database and message broker'
Run 'docker' @('compose', 'up', '-d', 'db', 'mqtt')
$dbContainer = (& docker compose ps -q db).Trim()
$health = ''
for ($i = 0; $i -lt 60; $i++) {
    $health = (& docker inspect -f '{{.State.Health.Status}}' $dbContainer).Trim()
    if ($health -eq 'healthy') { break }
    Start-Sleep -Seconds 2
}
if ($health -ne 'healthy') { throw "The database did not become ready (status: $health). Run 'docker compose logs db' to see why." }
Write-Host 'Database ready.'

Step '5/6 Database contents'
Push-Location backend
try {
    $hasData = (& $venvPython -c "from sqlalchemy import inspect; from app.db.session import engine; print(inspect(engine).has_table('vehicles'))").Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Could not reach the database. Check DATABASE_URL in .env uses port 5433.' }
    if ($hasData -eq 'True') {
        Write-Host 'Demo data already there: applying any new tables and opening fresh service slots.'
        Run $venvPython @('-m', 'alembic', 'upgrade', 'head')
        Run $venvPython @('scripts/extend_capacity.py')
    } else {
        Write-Host 'Empty database: adding the demo data (a few minutes).'
        Run $venvPython @('-m', 'app.db.seed')
        Run $venvPython @('-m', 'app.db.tenancy_seed')
        Run $venvPython @('-m', 'app.db.history_seed')
        Run $venvPython @('-m', 'app.db.demand_seed')
        Run $venvPython @('scripts/seed_telemetry.py')
        Run $venvPython @('-m', 'alembic', 'stamp', 'head')
    }
} finally {
    Pop-Location
}

Step '6/6 Prediction models'
if ($SkipModels) {
    Write-Host 'Skipped (-SkipModels).'
} else {
    $missing = @(& $venvPython 'ml/train/train_all.py' '--missing')
    if ($LASTEXITCODE -ne 0) { throw 'Could not check which models are trained.' }
    if ($missing.Count -eq 0) {
        Write-Host 'Already trained. (Retrain any time: python ml/train/train_all.py)'
    } else {
        Write-Host "Not trained yet: $($missing -join ', ')"
        Run $venvPython @('ml/train/train_all.py')
    }
}

if ($HybridModels) {
    Step 'Extra: the model for replayed real cars'
    if (Test-Path 'ml/artifacts/m2_obd_component_classifier.joblib') {
        Write-Host 'Already trained. (Retrain any time: python ml/train/train_all.py --hybrid-only)'
    } else {
        if (-not (Test-Path 'data/raw/carobd')) {
            Need 'git' 'Install Git from git-scm.com.'
            Write-Host 'Downloading the carOBD drives (about 92 MB).'
            Run 'git' @('clone', '--quiet', '--depth', '1', 'https://github.com/eron93br/carOBD', 'data/raw/carobd')
        }
        Write-Host 'Training. It prints nothing for several minutes.'
        Run $venvPython @('ml/train/train_all.py', '--hybrid-only')
    }
}

Step 'Done'
Write-Host 'Start the app with the steps in docs/running.md (section 4): the backend, the car simulator and the web app.'
Write-Host 'Keys only you can add to .env are listed above under "still empty".'
