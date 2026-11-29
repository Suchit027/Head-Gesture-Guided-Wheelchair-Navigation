# Windows installer for the wheelchair training simulator, face tracking (no ball).
#
# Double-click Install.bat rather than running this directly; it takes care of
# PowerShell's execution policy.
#
# What it does, skipping anything that is already in place:
#   1. Python: uses one already installed if it is 64-bit and 3.9-3.12;
#      only if there is none, installs Python 3.12 (the version
#      requirements.txt is verified against). Other Pythons are left alone.
#   2. Node.js: uses an installed Node 18+; only if there is none, and only if
#      the simulator has not been built yet (no out\index.html), installs the
#      current LTS. Node is needed once, for that build.
#   3. .venv: kept if it already exists with a suitable Python; otherwise
#      created (replacing one made with an unsuitable Python), and the backend
#      packages installed into it.
#   4. Builds the simulator into out\ via start.py --setup-only.
#   5. Downloads the MediaPipe face model, so the first start is quick.
#
# Afterwards, start the simulator with Start.bat.
#
# Safe to run again: a second run just checks everything and finishes quickly.
# Everything printed is also written to install.log in the project folder.
#
# Keep this file ASCII-only: Windows PowerShell 5.1 reads BOM-less files in the
# legacy code page.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is very slow with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Root '.venv'
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$Requirements = Join-Path $Root 'backend\requirements.txt'
$StartPy = Join-Path $Root 'start.py'
$BuiltIndex = Join-Path $Root 'out\index.html'

# Pythons accepted if already installed, most preferred first. 3.12 is the
# version requirements.txt is verified on; newer ones are not accepted because
# MediaPipe publishes Windows wheels for a limited range of Python versions.
$PyAccepted = @('3.12', '3.11', '3.10', '3.9')
$PyWingetId = 'Python.Python.3.12'
# Last 3.12 release with a Windows installer from python.org (later 3.12.x are source-only).
$PyFallbackUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
$NodeMinMajor = 18

function Say($message) { Write-Host "[install] $message" }

function Fail($message) {
    Write-Host ''
    Write-Host "[install] Could not finish: $message" -ForegroundColor Red
    Write-Host '[install] The full log is in install.log in the project folder.'
    Write-Host ''
    throw 'install failed'
}

# Run a native command and return its trimmed stdout, or $null if it failed or
# does not exist. Windows PowerShell 5.1 turns a native program's stderr into
# errors, which $ErrorActionPreference = 'Stop' would make fatal, so probes run
# with 'Continue'.
function Probe([string]$exe, [string[]]$arguments) {
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $exe @arguments 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        return (($out | Out-String).Trim())
    } catch {
        return $null
    }
}

# Run a setup step, streaming its output; stop with a clear message on failure.
function Run([string]$what, [string]$exe, [string[]]$arguments) {
    $ErrorActionPreference = 'Continue'
    # Out-Host: keeps the output out of the caller's return value, and puts it
    # in install.log (the transcript misses native output that is not piped).
    & $exe @arguments | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Fail "$what failed (exit code $LASTEXITCODE). The output above says why."
    }
}

# Installers update PATH in the registry, not in this already-running process.
function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user"
}

function Have-Winget {
    return [bool](Get-Command winget -ErrorAction SilentlyContinue)
}

function Winget-Install([string]$id, [string[]]$extra) {
    Say "Installing $id with winget ..."
    $arguments = @('install', '--exact', '--id', $id, '--source', 'winget', '--silent',
                   '--accept-package-agreements', '--accept-source-agreements') + $extra
    $ErrorActionPreference = 'Continue'
    & winget @arguments | Out-Host
    # Exit codes are not trusted here (winget reports "already installed" as an
    # error); the caller probes for the program afterwards instead.
    Refresh-Path
}

function Download([string]$url, [string]$dest) {
    Say "Downloading $url ..."
    try {
        Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
    } catch {
        Fail "could not download $url ($($_.Exception.Message)). Check the internet connection."
    }
}

# -- Python -------------------------------------------------------------------

# The Python code that decides whether an interpreter is usable: an accepted
# version, and 64-bit x86. MediaPipe ships only 64-bit x86 wheels for Windows,
# so a 32-bit or ARM Python would install but fail on mediapipe. Prints the
# interpreter's path and version if usable, nothing otherwise.
$PyCheck = "import sys, struct, platform; v = '%d.%d' % sys.version_info[:2]; ok = v in '$($PyAccepted -join ' ')'.split() and struct.calcsize('P') == 8 and platform.machine().upper() in ('AMD64', 'X86_64'); print(sys.executable + '|' + v if ok else '')"

# A usable installed Python as @(path, version), or $null. Looks through the
# py launcher, python on PATH and the default install folders.
function Find-Python {
    $candidates = @()
    foreach ($version in $PyAccepted) {
        $path = Probe 'py' @("-$version", '-c', 'import sys; print(sys.executable)')
        if ($path) { $candidates += $path }
    }
    # Skips the Microsoft Store "python" stub in WindowsApps, which only
    # offers to install Python.
    $onPath = Get-Command python -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\WindowsApps\*' } |
        ForEach-Object { $_.Source }
    if ($onPath) { $candidates += $onPath }
    foreach ($version in $PyAccepted) {
        $folder = 'Python' + ($version -replace '\.', '')
        $candidates += (Join-Path $env:LOCALAPPDATA "Programs\Python\$folder\python.exe")
        $candidates += (Join-Path $env:ProgramFiles "$folder\python.exe")
    }

    $found = @()
    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if ($candidate -and (Test-Path $candidate)) {
            $result = Probe $candidate @('-c', $PyCheck)
            if ($result) { $found += ,($result -split '\|') }
        }
    }
    # Most preferred version first.
    foreach ($version in $PyAccepted) {
        foreach ($item in $found) {
            if ($item[1] -eq $version) { return ,$item }
        }
    }
    return $null
}

function Ensure-Python {
    Say 'Checking for Python ...'
    $python = Find-Python
    if ($python) {
        Say "Python $($python[1]) is already installed, using it: $($python[0])"
        return $python[0]
    }
    Say "No suitable Python found (needs 64-bit Python $($PyAccepted[-1])-$($PyAccepted[0])); installing Python 3.12."

    if (Have-Winget) {
        # x64 on purpose, also on ARM PCs: MediaPipe has no Windows ARM wheels,
        # and x64 Python runs there under emulation.
        Winget-Install $PyWingetId @('--scope', 'user', '--architecture', 'x64')
        $python = Find-Python
    }

    if (-not $python) {
        Say 'Installing Python from python.org ...'
        $installer = Join-Path $env:TEMP 'python-3.12-amd64-installer.exe'
        Download $PyFallbackUrl $installer
        # Per-user install: no administrator rights needed.
        $proc = Start-Process -FilePath $installer -Wait -PassThru -ArgumentList @(
            '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_launcher=1',
            'Include_test=0', 'Include_doc=0')
        Remove-Item $installer -ErrorAction SilentlyContinue
        if ($proc.ExitCode -ne 0) { Fail "the Python installer failed (exit code $($proc.ExitCode))." }
        Refresh-Path
        $python = Find-Python
    }

    if (-not $python) {
        Fail 'Python 3.12 was installed but cannot be found. Restart the computer and run Install again.'
    }
    Say "Python $($python[1]) installed: $($python[0])"
    return $python[0]
}

# -- Node.js ------------------------------------------------------------------

function Node-Major {
    $version = Probe 'node' @('--version')       # e.g. v22.11.0
    if ($version -match '^v(\d+)\.') { return [int]$Matches[1] }
    return 0
}

function Ensure-Node {
    Say 'Checking for Node.js ...'
    if (Test-Path $BuiltIndex) {
        Say 'Simulator already built; Node.js not needed.'
        return
    }
    Refresh-Path
    $nodeDir = Join-Path $env:ProgramFiles 'nodejs'
    if ((Test-Path $nodeDir) -and ($env:Path -notlike "*$nodeDir*")) { $env:Path += ";$nodeDir" }

    $major = Node-Major
    if ($major -ge $NodeMinMajor) {
        Say "Node.js $major is already installed, using it."
        return
    }
    if ($major -gt 0) { Say "Node.js $major is too old (needs $NodeMinMajor+); installing the current LTS." }
    else { Say 'Node.js not found; installing the current LTS.' }

    if (Have-Winget) {
        Winget-Install 'OpenJS.NodeJS.LTS' @()
        if ((Test-Path $nodeDir) -and ($env:Path -notlike "*$nodeDir*")) { $env:Path += ";$nodeDir" }
        $major = Node-Major
    }

    if ($major -lt $NodeMinMajor) {
        Say 'Installing Node.js from nodejs.org (Windows will ask for permission) ...'
        try {
            $releases = Invoke-RestMethod -Uri 'https://nodejs.org/dist/index.json' -UseBasicParsing
        } catch {
            Fail "could not reach nodejs.org ($($_.Exception.Message)). Check the internet connection."
        }
        $lts = $releases | Where-Object { $_.lts -and $_.files -contains 'win-x64-msi' } | Select-Object -First 1
        if (-not $lts) { Fail 'could not find a Node.js LTS installer on nodejs.org.' }
        $msi = Join-Path $env:TEMP "node-$($lts.version)-x64.msi"
        Download "https://nodejs.org/dist/$($lts.version)/node-$($lts.version)-x64.msi" $msi
        $proc = Start-Process -FilePath 'msiexec.exe' -Wait -PassThru -Verb RunAs -ArgumentList @('/i', "`"$msi`"", '/qn', '/norestart')
        Remove-Item $msi -ErrorAction SilentlyContinue
        if ($proc.ExitCode -ne 0 -and $proc.ExitCode -ne 3010) {
            Fail "the Node.js installer failed (exit code $($proc.ExitCode))."
        }
        Refresh-Path
        if ((Test-Path $nodeDir) -and ($env:Path -notlike "*$nodeDir*")) { $env:Path += ";$nodeDir" }
        $major = Node-Major
    }

    if ($major -lt $NodeMinMajor) {
        Fail 'Node.js was installed but cannot be found. Restart the computer and run Install again.'
    }
    Say "Node.js $major installed."
}

# -- Python environment -------------------------------------------------------

function Ensure-Venv([string]$python) {
    Say 'Checking for the Python environment (.venv) ...'
    if (Test-Path $VenvPython) {
        $result = Probe $VenvPython @('-c', $PyCheck)
        if ($result) {
            Say "Python environment .venv already exists (Python $(($result -split '\|')[1])), keeping it."
            return
        }
        Say 'The existing .venv uses an unsuitable or broken Python; replacing it ...'
        Remove-Item -Recurse -Force $Venv
    } elseif (Test-Path $Venv) {
        Say 'Removing an incomplete .venv ...'
        Remove-Item -Recurse -Force $Venv
    }
    Say 'Creating the Python environment in .venv ...'
    Run 'Creating the Python environment' $python @('-m', 'venv', $Venv)
    Run 'Updating pip' $VenvPython @('-m', 'pip', 'install', '--upgrade', '--disable-pip-version-check', 'pip')
}

# -- main ---------------------------------------------------------------------

$logPath = Join-Path $Root 'install.log'
try { Start-Transcript -Path $logPath -Force | Out-Null } catch { }

$exitCode = 0
try {
    Write-Host ''
    Say 'Setting up the wheelchair simulator (face tracking, no ball).'
    Say 'The first run downloads a few hundred MB and takes several minutes.'
    Write-Host ''

    if (-not [Environment]::Is64BitOperatingSystem) {
        Fail 'face tracking needs 64-bit Windows (MediaPipe has no 32-bit version).'
    }

    $python = Ensure-Python
    Ensure-Node
    Ensure-Venv $python

    # start.py installs requirements.txt into .venv (stamped, so a repeat is a
    # no-op) and builds out\. Running it with the venv's own Python means it
    # uses the .venv just made instead of creating one from another Python.
    Say 'Installing the backend packages and building the simulator ...'
    Set-Location $Root
    Run 'Setup' $VenvPython @($StartPy, '--setup-only', '--method', 'face')

    Say 'Checking the face-tracking packages ...'
    Run 'Checking the installed packages' $VenvPython @('-c', 'import cv2, mediapipe, flask, flask_cors, numpy; print("[install] packages OK: mediapipe", mediapipe.__version__, "/ opencv", cv2.__version__)')

    Say 'Downloading the face model ...'
    # Run from backend\ so face_tracking (and the camera module it imports) resolve.
    Set-Location (Join-Path $Root 'backend')
    Run 'Downloading the face model' $VenvPython @('-c', "import face_tracking; print('[install] face model at', face_tracking.ensure_model())")
    Set-Location $Root

    Write-Host ''
    Say 'All done.'
    Say 'To start the simulator: double-click Start.bat in the project folder.'
    Say 'If the camera does not come on: Settings > Privacy & security > Camera >'
    Say '  turn on "Camera access" and "Let desktop apps access your camera".'
    Write-Host ''
} catch {
    if ($_.Exception.Message -ne 'install failed') {
        Write-Host ''
        Write-Host "[install] Unexpected error: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host "[install] at $($_.InvocationInfo.PositionMessage)"
        Write-Host '[install] The full log is in install.log in the project folder.'
    }
    $exitCode = 1
} finally {
    try { Stop-Transcript | Out-Null } catch { }
}
exit $exitCode
