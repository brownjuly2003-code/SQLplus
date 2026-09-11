#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Idempotent PostgreSQL 16.15 install for SQLplus on Windows (EDB, service).

.DESCRIPTION
  If service postgresql-x64-16 exists: only ensure it is Running.
  Otherwise download the pinned installer, print SHA-256, install unattended
  (server + command line tools only), wait until the service is Running, and
  write generated passwords to %APPDATA%\postgresql\pgpass.conf.
  Passwords are never printed or written anywhere else.
#>
[CmdletBinding()]
param(
    [switch]$HelpOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ServiceName = 'postgresql-x64-16'
$Port = 5432
$Superuser = 'postgres'
$InstallerUrl = 'https://get.enterprisedb.com/postgresql/postgresql-16.15-2-windows-x64.exe'
$InstallerName = 'postgresql-16.15-2-windows-x64.exe'
$ExpectedSize = 366835832
$ExpectedSha256 = '378b35a317ae6c96aaf37af2f81652ccc15dd6fdae31e17ef5ef20b6adf442d8'
$Prefix = 'C:\Program Files\PostgreSQL\16'
$DataDir = 'C:\Program Files\PostgreSQL\16\data'

function Write-Info {
    param([string]$Message)
    Write-Host "[sqlplus-pg] $Message"
}

function Get-PgPassPath {
    return (Join-Path $env:APPDATA 'postgresql\pgpass.conf')
}

function New-SqlPlusPassword {
    $alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $chars = New-Object char[] 24
    for ($i = 0; $i -lt 24; $i++) {
        $chars[$i] = $alphabet[$bytes[$i] % $alphabet.Length]
    }
    $chars[0] = [char]'A'
    $chars[1] = [char]'b'
    $chars[2] = [char]'2'
    return (-join $chars)
}

function Update-PgPassEntry {
    param(
        [string]$HostName,
        [int]$PortNumber,
        [string]$Database,
        [string]$User,
        [string]$Password
    )
    $dir = Join-Path $env:APPDATA 'postgresql'
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir | Out-Null
    }
    $file = Join-Path $dir 'pgpass.conf'
    $prefix = '{0}:{1}:{2}:{3}:' -f $HostName, $PortNumber, $Database, $User
    $kept = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $file) {
        foreach ($line in [System.IO.File]::ReadAllLines($file)) {
            if (-not $line.StartsWith($prefix)) {
                [void]$kept.Add($line)
            }
        }
    }
    [void]$kept.Add($prefix + $Password)
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [System.IO.File]::WriteAllLines($file, $kept.ToArray(), $utf8)
}

function Save-SqlPlusPgPass {
    param(
        [string]$PostgresPassword,
        [string]$AssistPassword,
        [string]$RoPassword
    )
    foreach ($hostName in @('localhost', '127.0.0.1')) {
        Update-PgPassEntry -HostName $hostName -PortNumber $Port -Database '*' -User $Superuser -Password $PostgresPassword
        Update-PgPassEntry -HostName $hostName -PortNumber $Port -Database 'assist' -User 'assist_app' -Password $AssistPassword
        Update-PgPassEntry -HostName $hostName -PortNumber $Port -Database 'northwind' -User 'northwind_ro' -Password $RoPassword
    }
    Write-Info ("pgpass written to {0} (not printed)" -f (Get-PgPassPath))
}

function Get-ServiceObject {
    return Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
}

function Wait-PgServiceRunning {
    param([int]$TimeoutSec = 300)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $svc = Get-ServiceObject
        if ($null -eq $svc) {
            Start-Sleep -Seconds 2
            continue
        }
        if ($svc.Status -ne 'Running') {
            try {
                Start-Service -Name $ServiceName
            } catch {
                # installer may still be creating the service
            }
        }
        $svc.Refresh()
        if ($svc.Status -eq 'Running') {
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $iar = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
                $ok = $iar.AsyncWaitHandle.WaitOne(1000, $false)
                if ($ok -and $client.Connected) {
                    return
                }
            } catch {
            } finally {
                $client.Close()
            }
        }
        Start-Sleep -Seconds 2
    }
    throw "Service $ServiceName did not become Running on port $Port within $TimeoutSec s"
}

function Read-PgPassEntry {
    param(
        [string]$HostName,
        [int]$PortNumber,
        [string]$Database,
        [string]$User
    )
    $file = Get-PgPassPath
    if (-not (Test-Path -LiteralPath $file)) {
        return $null
    }
    $prefix = '{0}:{1}:{2}:{3}:' -f $HostName, $PortNumber, $Database, $User
    foreach ($line in [System.IO.File]::ReadAllLines($file)) {
        if ($line.StartsWith($prefix)) {
            return $line.Substring($prefix.Length)
        }
    }
    return $null
}

function Test-SqlPlusSuperuserPgPass {
    foreach ($hostName in @('localhost', '127.0.0.1')) {
        $have = Read-PgPassEntry -HostName $hostName -PortNumber $Port -Database '*' -User $Superuser
        if ($have) {
            return $true
        }
    }
    return $false
}

function Repair-PostgresqlConfBom {
    $conf = Join-Path $DataDir 'postgresql.conf'
    if (-not (Test-Path -LiteralPath $conf)) {
        return
    }
    $bytes = [System.IO.File]::ReadAllBytes($conf)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 239 -and $bytes[1] -eq 187 -and $bytes[2] -eq 191) {
        Write-Info 'stripping UTF-8 BOM from postgresql.conf (this EDB initcluster writes BOM; postgres rejects it)'
        $new = New-Object byte[] ($bytes.Length - 3)
        [System.Array]::Copy($bytes, 3, $new, 0, $new.Length)
        [System.IO.File]::WriteAllBytes($conf, $new)
    }
}

function Get-InstallerPath {
    return (Join-Path $env:TEMP $InstallerName)
}

function Get-FileSha256Lower {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Invoke-InstallerHelp {
    param([string]$InstallerPath)
    $helpFile = Join-Path $env:TEMP 'sqlplus-edb16-help.txt'
    $errFile = Join-Path $env:TEMP 'sqlplus-edb16-help.err'
    foreach ($f in @($helpFile, $errFile)) {
        if (Test-Path -LiteralPath $f) {
            Remove-Item -LiteralPath $f -Force
        }
    }
    $proc = Start-Process -FilePath $InstallerPath -ArgumentList @('--help', '--unattendedmodeui', 'none') `
        -Wait:$false -PassThru -NoNewWindow `
        -RedirectStandardOutput $helpFile -RedirectStandardError $errFile
    $finished = $proc.WaitForExit(8000)
    if (-not $finished) {
        try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
        Write-Info 'installer --help timed out; using documented EDB option names'
        return ''
    }
    $text = ''
    if (Test-Path -LiteralPath $helpFile) {
        $text += [System.IO.File]::ReadAllText($helpFile)
    }
    if (Test-Path -LiteralPath $errFile) {
        $text += "`n" + [System.IO.File]::ReadAllText($errFile)
    }
    return $text
}

function Resolve-InstallerComponents {
    param([string]$HelpText)
    $server = 'server'
    $cli = 'commandlinetools'
    $admin = 'pgAdmin'
    $stack = 'stackbuilder'
    if ($HelpText) {
        if ($HelpText -cmatch 'commandlinetools') { $cli = 'commandlinetools' }
        elseif ($HelpText -cmatch 'commandLineTools') { $cli = 'commandLineTools' }
        elseif ($HelpText -match 'command.?line.?tools') { $cli = 'commandlinetools' }
        if ($HelpText -cmatch 'pgAdmin4') { $admin = 'pgAdmin4' }
        elseif ($HelpText -cmatch 'pgAdmin') { $admin = 'pgAdmin' }
        elseif ($HelpText -match 'pgadmin') { $admin = 'pgAdmin' }
        if ($HelpText -cmatch 'stackbuilder') { $stack = 'stackbuilder' }
        elseif ($HelpText -cmatch 'StackBuilder') { $stack = 'StackBuilder' }
        Write-Info 'parsed component names from installer --help'
    } else {
        Write-Info 'using documented EDB component names: server,commandlinetools / pgAdmin,stackbuilder'
    }
    return @{
        Enable  = "$server,$cli"
        Disable = "$admin,$stack"
    }
}

function Install-PostgreSQL16 {
    $installer = Get-InstallerPath
    if ((Test-Path -LiteralPath $installer) -and ((Get-Item -LiteralPath $installer).Length -eq $ExpectedSize)) {
        $sha = Get-FileSha256Lower -Path $installer
        if ($sha -eq $ExpectedSha256) {
            Write-Info "installer already present ($installer), skip download"
        } else {
            Write-Info 'installer size matches but SHA-256 does not; re-downloading'
            Remove-Item -LiteralPath $installer -Force
        }
    }
    if (-not (Test-Path -LiteralPath $installer)) {
        Write-Info "downloading $InstallerUrl"
        $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
        if ($null -eq $curl) {
            throw 'curl.exe not found; cannot download installer'
        }
        & curl.exe -L --fail --retry 3 --retry-delay 2 --output $installer $InstallerUrl
        if ($LASTEXITCODE -ne 0) {
            throw "download failed with curl exit $LASTEXITCODE"
        }
    }
    $size = (Get-Item -LiteralPath $installer).Length
    $sha = Get-FileSha256Lower -Path $installer
    Write-Info "installer size: $size bytes"
    Write-Info "SHA-256: $sha"
    if ($size -ne $ExpectedSize) {
        throw "installer size $size != expected $ExpectedSize"
    }
    if ($sha -ne $ExpectedSha256) {
        throw "installer SHA-256 $sha != expected $ExpectedSha256"
    }

    # This build's --help opens a GUI and hangs; option names confirmed by the
    # installer itself: --mode unattended is accepted, --mode=unattended is not.
    $components = Resolve-InstallerComponents -HelpText ''

    $superPw = New-SqlPlusPassword
    $assistPw = New-SqlPlusPassword
    $roPw = New-SqlPlusPassword
    Save-SqlPlusPgPass -PostgresPassword $superPw -AssistPassword $assistPw -RoPassword $roPw

    # Space-separated flags. Prefix/datadir omitted: EDB defaults to
    # C:\Program Files\PostgreSQL\16 and \data (spaces break Start-Process).
    $argList = @(
        '--mode', 'unattended',
        '--unattendedmodeui', 'none',
        '--superaccount', $Superuser,
        '--superpassword', $superPw,
        '--serverport', [string]$Port,
        '--servicename', $ServiceName,
        '--enable-components', $components.Enable,
        '--disable-components', $components.Disable
    )
    Write-Info ("running unattended installer; enable={0} disable={1}" -f $components.Enable, $components.Disable)
    $proc = Start-Process -FilePath $installer -ArgumentList $argList -Wait -PassThru -NoNewWindow
    Repair-PostgresqlConfBom
    if ($proc.ExitCode -ne 0) {
        Write-Info "installer exited $($proc.ExitCode); binaries/service may still be present - continuing"
    }
    Wait-PgServiceRunning
    Write-Info "PostgreSQL 16 service $ServiceName is Running on port $Port"
}

if ($HelpOnly) {
    $installer = Get-InstallerPath
    $help = Invoke-InstallerHelp -InstallerPath $installer
    Write-Info ('help dumped {0} chars' -f $help.Length)
    return
}
$existing = Get-ServiceObject
if ($null -ne $existing) {
    Write-Info "service $ServiceName exists; ensuring Running (no reinstall, no password reset)"
    if ($existing.Status -ne 'Running') {
        Start-Service -Name $ServiceName
    }
    Wait-PgServiceRunning
    if (-not (Test-SqlPlusSuperuserPgPass)) {
        $pgpass = Get-PgPassPath
        throw ("ERROR: service {0} is Running but {1} has no {2} password for localhost:{3}. This script will not reset the cluster password or edit pg_hba.conf. Restore the pgpass lines for {2} / assist_app / northwind_ro, or reinstall deliberately (remove the service and data directory, then re-run this script)." -f $ServiceName, $pgpass, $Superuser, $Port)
    }
    Write-Info "service $ServiceName is Running"
    return
}

Install-PostgreSQL16
