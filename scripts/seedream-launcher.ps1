# seedream launcher for Windows.
#
# Opens a small window. On the first run it sets everything up with a progress
# bar: it downloads a private copy of Python into the "runtime" folder (no
# installer, no admin rights, nothing changed on the rest of the PC), installs
# the add-ons and adds Desktop and Start menu shortcuts. Then it runs seedream
# in the background and the window becomes a small control panel.
#
# Keep this file ASCII-only: Windows PowerShell 5.1 reads scripts without a BOM
# in the local code page.

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.Windows.Forms.Application]::EnableVisualStyles()
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "runtime"
$Python = Join-Path $Runtime "python.exe"
$Requirements = Join-Path $Root "requirements.txt"
$Marker = Join-Path $Runtime ".requirements-installed"
$LogDir = Join-Path $Root "logs"
$IconPath = Join-Path $Root "assets\seedream.ico"
$Port = 8754
$Url = "http://127.0.0.1:$Port/"
$PyVersion = "3.12.10"
$Arch = "amd64"
if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { $Arch = "arm64" }
$PyZipUrl = "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-$Arch.zip"
$GetPipUrl = "https://bootstrap.pypa.io/get-pip.py"

$script:Phase = "setup"      # setup -> running -> exiting
$script:Cancelled = $false
$script:Server = $null

function Show-Message($text, $icon = "Information") {
    [void][System.Windows.Forms.MessageBox]::Show($text, "seedream", "OK", $icon)
}

# --- Before anything: refuse to run from inside a zip -----------------------

if ($Root -like "$env:TEMP*" -or $Root -match "\.zip\\") {
    Show-Message ("seedream needs to be unzipped first.`n`n" +
        "1. Close this message.`n" +
        "2. Right-click the seedream zip file and choose 'Extract All...'.`n" +
        "3. Open the extracted folder and double-click 'Start Seedream'.") "Warning"
    exit 1
}

# --- Only one launcher at a time ---------------------------------------------

$mutex = New-Object System.Threading.Mutex($false, "Local\seedream-launcher")
try {
    $other = -not $mutex.WaitOne(0)
} catch [System.Threading.AbandonedMutexException] {
    $other = $false   # the previous launcher crashed; we own the lock now
}

function Get-Local($path) {
    try {
        $request = [System.Net.HttpWebRequest]::Create($Url + $path)
        $request.Proxy = $null
        $request.Timeout = 1500
        $response = $request.GetResponse()
        $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
        $text = $reader.ReadToEnd()
        $response.Close()
        return $text
    } catch {
        return $null
    }
}

if ($other) {
    if (Get-Local "healthz") {
        Start-Process $Url
    } else {
        Show-Message "seedream is already starting. Please wait for its window."
    }
    exit 0
}

# Files downloaded from the internet are marked as unsafe; clear the mark so
# Windows does not block the scripts.
Get-ChildItem -Path $Root -Recurse -File -ErrorAction SilentlyContinue |
    Unblock-File -ErrorAction SilentlyContinue

# --- Window --------------------------------------------------------------------

$form = New-Object System.Windows.Forms.Form
$form.Text = "seedream"
$form.ClientSize = New-Object System.Drawing.Size(480, 230)
$form.FormBorderStyle = "FixedSingle"
$form.MaximizeBox = $false
$form.StartPosition = "CenterScreen"
$form.BackColor = [System.Drawing.Color]::White
$form.Font = New-Object System.Drawing.Font("Segoe UI", 10)
if (Test-Path $IconPath) { $form.Icon = New-Object System.Drawing.Icon($IconPath) }

$title = New-Object System.Windows.Forms.Label
$title.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 15)
$title.Location = New-Object System.Drawing.Point(24, 18)
$title.Size = New-Object System.Drawing.Size(432, 34)
$title.Text = "Setting up seedream"
$form.Controls.Add($title)

$status = New-Object System.Windows.Forms.Label
$status.Location = New-Object System.Drawing.Point(26, 58)
$status.Size = New-Object System.Drawing.Size(430, 44)
$status.Text = "Getting ready..."
$form.Controls.Add($status)

$bar = New-Object System.Windows.Forms.ProgressBar
$bar.Location = New-Object System.Drawing.Point(26, 108)
$bar.Size = New-Object System.Drawing.Size(370, 22)
$bar.Minimum = 0
$bar.Maximum = 100
$form.Controls.Add($bar)

$percent = New-Object System.Windows.Forms.Label
$percent.Location = New-Object System.Drawing.Point(402, 108)
$percent.Size = New-Object System.Drawing.Size(56, 22)
$percent.TextAlign = "MiddleRight"
$percent.Font = New-Object System.Drawing.Font("Segoe UI Semibold", 10)
$percent.Text = "0%"
$form.Controls.Add($percent)

$detail = New-Object System.Windows.Forms.Label
$detail.Location = New-Object System.Drawing.Point(26, 136)
$detail.Size = New-Object System.Drawing.Size(430, 40)
$detail.ForeColor = [System.Drawing.Color]::DimGray
$detail.Font = New-Object System.Drawing.Font("Segoe UI", 9)
$detail.Text = "The first start takes a few minutes. Later starts take a few seconds."
$form.Controls.Add($detail)

function New-Button($text, $x, $width) {
    $button = New-Object System.Windows.Forms.Button
    $button.Text = $text
    $button.Location = New-Object System.Drawing.Point($x, 182)
    $button.Size = New-Object System.Drawing.Size($width, 32)
    $button.Visible = $false
    $form.Controls.Add($button)
    return $button
}
$openButton = New-Button "Open seedream" 26 150
$logButton = New-Button "Show log" 186 110
$stopButton = New-Button "Stop seedream" 306 150

function Pump { [System.Windows.Forms.Application]::DoEvents() }

function Set-Progress($value, $text, $more) {
    $value = [Math]::Max(0, [Math]::Min(100, [int]$value))
    $bar.Style = "Continuous"
    $bar.Value = $value
    $percent.Text = "$value%"
    if ($text) { $status.Text = $text }
    if ($null -ne $more) { $detail.Text = $more }
    Pump
}

function Assert-NotCancelled {
    Pump
    if ($script:Cancelled) { throw "cancelled" }
}

# --- Setup steps -----------------------------------------------------------------

function Get-File($url, $destination, $from, $to, $text) {
    $request = [System.Net.HttpWebRequest]::Create($url)
    $request.UserAgent = "seedream-setup"
    if ($request.Proxy) {
        $request.Proxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials
    }
    $response = $request.GetResponse()
    $total = $response.ContentLength
    $source = $response.GetResponseStream()
    $target = [System.IO.File]::Create($destination)
    $buffer = New-Object byte[] 65536
    $done = 0
    try {
        while (($read = $source.Read($buffer, 0, $buffer.Length)) -gt 0) {
            $target.Write($buffer, 0, $read)
            $done += $read
            if ($total -gt 0) {
                $more = "{0:N1} MB of {1:N1} MB" -f ($done / 1MB), ($total / 1MB)
                Set-Progress ($from + ($to - $from) * $done / $total) $text $more
            }
            Assert-NotCancelled
        }
    } finally {
        $target.Close()
        $source.Close()
        $response.Close()
    }
}

# Run a program with no window, moving the bar slowly toward $to meanwhile and
# showing its latest output line. Returns the exit code.
function Invoke-Hidden($arguments, $log, $from, $to, $text) {
    $process = Start-Process -FilePath $Python -ArgumentList $arguments -WorkingDirectory $Root `
        -WindowStyle Hidden -RedirectStandardOutput $log -RedirectStandardError "$log.err" -PassThru
    $null = $process.Handle  # keeps ExitCode available after exit
    $value = [double]$from
    while (-not $process.HasExited) {
        $value += ($to - $value) * 0.02
        $line = ""
        try { $line = Get-Content $log -Tail 1 -ErrorAction SilentlyContinue } catch { }
        if ($line.Length -gt 70) { $line = $line.Substring(0, 70) + "..." }
        Set-Progress $value $text $line
        Start-Sleep -Milliseconds 150
        if ($script:Cancelled) {
            try { $process.Kill() } catch { }
            throw "cancelled"
        }
    }
    $process.WaitForExit()
    return $process.ExitCode
}

function New-Shortcut($path) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`""
    $shortcut.WorkingDirectory = $Root
    $shortcut.Description = "Start seedream"
    $shortcut.WindowStyle = 7  # minimized: hides the brief PowerShell flash
    if (Test-Path $IconPath) { $shortcut.IconLocation = "$IconPath,0" }
    $shortcut.Save()
}

function Install-Everything($firstRun) {
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

    if (-not (Test-Path $Python)) {
        $zip = Join-Path $env:TEMP "seedream-python-$PyVersion.zip"
        Get-File $PyZipUrl $zip 0 45 "Downloading Python (step 1 of 4)"

        Set-Progress 46 "Unpacking Python (step 2 of 4)" ""
        $staging = "$Runtime.partial"
        if (Test-Path $staging) { Remove-Item $staging -Recurse -Force }
        [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $staging)
        # The embeddable Python ignores site-packages until "import site" is on.
        Get-ChildItem $staging -Filter "python*._pth" | ForEach-Object {
            (Get-Content $_.FullName) -replace "^#\s*import site", "import site" |
                Set-Content $_.FullName -Encoding ASCII
        }
        if (Test-Path $Runtime) { Remove-Item $Runtime -Recurse -Force }
        Rename-Item $staging $Runtime
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
        Assert-NotCancelled
    }

    if (-not (Test-Path (Join-Path $Runtime "Lib\site-packages\pip"))) {
        $getPip = Join-Path $Runtime "get-pip.py"
        Get-File $GetPipUrl $getPip 50 58 "Downloading the package installer (step 3 of 4)"
        $code = Invoke-Hidden "`"$getPip`" --no-warn-script-location --disable-pip-version-check" `
            (Join-Path $LogDir "setup-pip.log") 58 72 "Setting up the package installer (step 3 of 4)"
        if ($code -ne 0) { throw "Could not set up the package installer (pip)." }
    }

    $wanted = (Get-FileHash $Requirements -Algorithm SHA256).Hash
    $have = ""
    if (Test-Path $Marker) { $have = (Get-Content $Marker -Raw).Trim() }
    if ($wanted -ne $have) {
        $code = Invoke-Hidden "-m pip install --disable-pip-version-check --no-warn-script-location -r `"$Requirements`"" `
            (Join-Path $LogDir "setup-packages.log") 72 96 "Installing add-ons (step 4 of 4)"
        if ($code -eq 0) {
            Set-Content -Path $Marker -Value $wanted
        } else {
            # seedream still runs without them, just without thumbnails.
            $detail.Text = "Some add-ons could not be installed; seedream will still work."
        }
    }

    if ($firstRun) {
        Set-Progress 98 "Adding shortcuts to the Desktop and Start menu" ""
        try {
            New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "seedream.lnk")
            New-Shortcut (Join-Path ([Environment]::GetFolderPath("Programs")) "seedream.lnk")
        } catch { }
        Set-Progress 100 "Setup complete" ""
    }
}

# --- Running ---------------------------------------------------------------------

function Get-RunningVideoCount {
    $text = Get-Local "api/jobs"
    if (-not $text) { return 0 }
    try { return @((ConvertFrom-Json $text).jobs).Count } catch { return 0 }
}

function Stop-Server {
    if ($script:Server -and -not $script:Server.HasExited) {
        try { $script:Server.Kill() } catch { }
    }
}

function Confirm-Stop {
    $running = Get-RunningVideoCount
    if ($running -gt 0) {
        $answer = [System.Windows.Forms.MessageBox]::Show(
            "$running video(s) are still being made.`n`nIf you stop now, they keep going at OpenRouter and are saved the next time you start seedream.`n`nStop seedream?",
            "seedream", "YesNo", "Question")
        return $answer -eq "Yes"
    }
    return $true
}

function Show-Running {
    $title.Text = "seedream is running"
    $status.Text = "seedream is open in your web browser. Keep this window open (you can minimize it) while you use seedream."
    $bar.Visible = $false
    $percent.Visible = $false
    $detail.Text = "Address: $Url"
    $openButton.Visible = $true
    $logButton.Visible = $true
    $stopButton.Visible = $true
    $script:Phase = "running"
}

function Start-Server {
    if (Get-Local "healthz") {
        Start-Process $Url
        return $false   # another copy is already serving
    }
    $title.Text = "Starting seedream"
    Set-Progress 100 "Starting seedream..." ""
    $bar.Style = "Marquee"
    $percent.Text = ""
    $env:PYTHONUNBUFFERED = "1"
    $script:Server = Start-Process -FilePath $Python `
        -ArgumentList "`"$(Join-Path $Root 'seedream-web.py')`" --no-browser --port $Port" `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $LogDir "seedream.log") `
        -RedirectStandardError (Join-Path $LogDir "seedream-errors.log")
    $null = $script:Server.Handle
    $deadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $deadline) {
        if ($script:Server.HasExited) {
            throw "seedream stopped while starting. Click 'Show log' for details."
        }
        if (Get-Local "healthz") {
            Start-Process $Url
            return $true
        }
        Start-Sleep -Milliseconds 300
        Assert-NotCancelled
    }
    throw "seedream did not start within 45 seconds."
}

function Open-Log {
    $log = Join-Path $LogDir "seedream-errors.log"
    if (-not (Test-Path $log)) { $log = Join-Path $LogDir "seedream.log" }
    if (Test-Path $log) { Start-Process notepad.exe -ArgumentList "`"$log`"" }
}

$openButton.Add_Click({ Start-Process $Url })
$logButton.Add_Click({ Open-Log })
$stopButton.Add_Click({ $form.Close() })

$form.Add_FormClosing({
    param($source, $e)
    if ($script:Phase -eq "setup") {
        $answer = [System.Windows.Forms.MessageBox]::Show(
            "Stop starting seedream? You can start it again later.", "seedream", "YesNo", "Question")
        if ($answer -eq "Yes") { $script:Cancelled = $true }
        $e.Cancel = $true   # the setup loop notices and closes the window
    } elseif ($script:Phase -eq "running") {
        if (Confirm-Stop) { Stop-Server } else { $e.Cancel = $true }
    }
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 2000
$timer.Add_Tick({
    if ($script:Phase -eq "running" -and $script:Server -and $script:Server.HasExited) {
        $timer.Stop()
        $title.Text = "seedream stopped"
        $status.Text = "seedream stopped unexpectedly. Click 'Show log' for details, then close this window and start seedream again."
        $openButton.Visible = $false
        $stopButton.Text = "Close"
        $script:Server = $null
    }
})

# --- Main ------------------------------------------------------------------------

$form.Show()
Pump
try {
    $firstRun = -not (Test-Path $Marker)
    if (-not $firstRun) {
        $title.Text = "Starting seedream"
        $detail.Text = ""
    }
    # Every step is skipped when it is already done, so later starts are quick;
    # an updated requirements.txt is picked up automatically.
    Install-Everything $firstRun
    if (Start-Server) {
        Show-Running
        $timer.Start()
        $form.Activate()
        [System.Windows.Forms.Application]::Run($form)
    } else {
        $script:Phase = "exiting"
        $form.Close()
    }
} catch {
    $message = $_.Exception.Message
    $script:Phase = "exiting"
    Stop-Server
    if ($message -ne "cancelled") {
        $help = "Something went wrong while starting seedream:`n`n$message`n`n" +
            "Check that you are connected to the internet, then try again. " +
            "If it keeps happening, send the files in the 'logs' folder to whoever gave you seedream."
        Show-Message $help "Error"
    }
    $form.Close()
} finally {
    $mutex.ReleaseMutex()
}
