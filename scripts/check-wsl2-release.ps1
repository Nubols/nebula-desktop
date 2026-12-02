#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^/[a-zA-Z0-9_./-]+$')][string]$Candidate,
    [Parameter(Mandatory)][string]$StateRoot,
    [string]$BuildDistro = 'Ubuntu',
    [ValidateSet('22.04', '24.04')][string[]]$Ubuntu = @('22.04', '24.04'),
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$logPath = $null

function Invoke-Wsl([string[]]$Arguments) {
    $output = & wsl.exe @Arguments 2>&1
    $exit = $LASTEXITCODE
    $result = ($output -join [Environment]::NewLine).Replace([string][char]0, '').Trim()
    if ($logPath) {
        Add-Content -LiteralPath $logPath -Value @("wsl.exe $($Arguments -join ' ')", $result)
    }
    if ($exit -ne 0) { throw "wsl.exe exited with $exit. $result" }
    return $result
}

function Get-Distros {
    (Invoke-Wsl @('--list', '--quiet')) -split '\r?\n' | ForEach-Object { $_.Trim() }
}

function Get-FileDigest([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'This release contains x86_64 artifacts. Run the check on x64 Windows.'
}

$StateRoot = [IO.Path]::GetFullPath($StateRoot)
if ($StateRoot -notmatch '^[A-Za-z]:\\') { throw 'StateRoot must be on a local Windows drive.' }
[void][IO.Directory]::CreateDirectory($StateRoot)
$base = @('-d', $BuildDistro, '--exec')
$wslVersion = Invoke-Wsl @('--version')
$windows = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$owner = $Candidate.TrimEnd('/') + '/sources/nubols-desktop'
$null = Invoke-Wsl ($base + @('python3', "$owner/scripts/linux_release.py", 'report', '--candidate', $Candidate))
$report = Invoke-Wsl ($base + @('cat', "$Candidate/report.json")) | ConvertFrom-Json
if ($report.status -ne 'qualified-not-published') { throw 'The Linux candidate must be qualified first.' }
$manifest = Invoke-Wsl ($base + @('cat', "$Candidate/manifest.json")) | ConvertFrom-Json
$release = $report.stages.'agent-build'.data.release
if ($release -notmatch '^work/agent-build/attempt-\d+/release$') { throw 'Invalid Agent artifact path.' }
$agentHash = $report.artifacts.agent.nubols
$archiveHash = $report.artifacts.agent.'nubols-linux-x86_64.tar.gz'
$version = Invoke-Wsl ($base + @('cat', "$Candidate/$release/latest.txt"))
if ($version -notmatch '^v?\d+\.\d+\.\d+([-+][a-zA-Z0-9.-]+)?$') { throw 'Invalid Agent version.' }
$version = $version.TrimStart('v')
$runnerHash = Get-FileDigest $PSCommandPath

foreach ($target in $Ubuntu | Select-Object -Unique) {
    $image = switch ($target) {
        '22.04' { $manifest.images.agent }
        '24.04' { $manifest.images.agent_checks }
    }
    if ($image -notmatch "^ubuntu:$([regex]::Escape($target))@sha256:[0-9a-f]{64}$") {
        throw "The candidate lacks a pinned Ubuntu $target image."
    }
    $inputs = [ordered]@{
        manifest_sha256 = $report.manifest_sha256
        agent_sha256 = $agentHash
        archive_sha256 = $archiveHash
        runner_sha256 = $runnerHash
        ubuntu_image = $image
        windows_build = "$($windows.CurrentBuildNumber).$($windows.UBR)"
        wsl_version = $wslVersion
    }
    $fingerprint = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData(
        [Text.Encoding]::UTF8.GetBytes(($inputs | ConvertTo-Json -Compress))
    )).ToLowerInvariant()
    $targetRoot = Join-Path $StateRoot "$($report.manifest_sha256.Substring(0, 16))/ubuntu-$target/$fingerprint"
    [void][IO.Directory]::CreateDirectory($targetRoot)
    $lock = [IO.File]::Open((Join-Path $targetRoot '.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        $reused = $false
        if (!$Force) {
            foreach ($previous in Get-ChildItem -LiteralPath $targetRoot -Directory -Filter 'attempt-*') {
                $receiptPath = Join-Path $previous.FullName 'receipt.json'
                if (!(Test-Path -LiteralPath $receiptPath)) { continue }
                $receipt = Get-Content -Raw -LiteralPath $receiptPath | ConvertFrom-Json
                $evidence = Join-Path $previous.FullName 'evidence.json'
                if ($receipt.fingerprint -ne $fingerprint -or $receipt.status -ne 'passed' -or
                    !(Test-Path -LiteralPath $evidence) -or (Get-FileDigest $evidence) -ne $receipt.evidence_sha256) {
                    throw "Invalid WSL evidence at $($previous.FullName). Use -Force for a fresh attempt."
                }
                Write-Output "Ubuntu ${target}: verified cached pass in $($previous.FullName)"
                $reused = $true
                break
            }
        }
        if ($reused) { continue }

        $id = [guid]::NewGuid().ToString('N')
        $distro = "NebulaQualification-$id"
        $attempt = Join-Path $targetRoot "attempt-$id"
        [void][IO.Directory]::CreateDirectory($attempt)
        $logPath = Join-Path $attempt 'commands.log'
        $container = $null
        $importAttempted = $false
        $guest = @('-d', $distro, '-u', 'root', '--cd', '/', '--exec')
        Write-Output "Testing Ubuntu $target in a fresh WSL 2 distribution. Log in $logPath"
        try {
            if ($distro -in @(Get-Distros)) { throw "The test distro name is already in use." }
            $mount = Invoke-Wsl ($base + @('wslpath', '-a', '-u', $attempt))
            $null = Invoke-Wsl ($base + @('test', '-d', $mount))
            try {
                $null = Invoke-Wsl ($base + @('docker', 'image', 'inspect', '--format', '{{.Id}}', $image))
            } catch {
                $null = Invoke-Wsl ($base + @('docker', 'pull', '--platform', 'linux/amd64', $image))
            }
            $container = Invoke-Wsl ($base + @('docker', 'create', '--pull', 'never', '--platform', 'linux/amd64', $image))
            if ($container -notmatch '^[a-f0-9]{64}$') { throw 'Unexpected Docker container identifier.' }
            $null = Invoke-Wsl ($base + @('docker', 'export', '--output', "$mount/rootfs.tar", $container))
            $null = Invoke-Wsl ($base + @('tar', '-cf', "$mount/source.tar", '-C', "$Candidate/sources/nubols-agent",
                'scripts/install.sh', 'tests/compatibility/install_test.py', 'tests/compatibility/run.py',
                '--exclude=__pycache__', 'tests/compatibility/fixtures'))
            $null = Invoke-Wsl ($base + @('tar', '-cf', "$mount/release.tar", '-C', "$Candidate/$release", 'latest.txt', "v$version", 'upgrade-fixture'))
            $disk = Join-Path $attempt 'distro'
            [void][IO.Directory]::CreateDirectory($disk)
            $importAttempted = $true
            $null = Invoke-Wsl @('--import', $distro, $disk, (Join-Path $attempt 'rootfs.tar'), '--version', '2')
            $kernel = Invoke-Wsl ($guest + @('uname', '-r'))
            if ($kernel -notmatch '(?i)WSL2') { throw "Expected WSL 2, detected $kernel." }
            $os = Invoke-Wsl ($guest + @('cat', '/etc/os-release'))
            if ($os -notmatch '(?m)^ID=ubuntu\r?$' -or $os -notmatch "(?m)^VERSION_ID=.?(?:$([regex]::Escape($target))).?\r?$") {
                throw "Expected Ubuntu $target."
            }
            $null = Invoke-Wsl ($guest + @('apt-get', 'update'))
            $dependencies = @('bash', 'curl', 'git', 'tar', 'util-linux', 'passwd', 'ca-certificates', 'libstdc++6', 'python3')
            $libraries = if ($target -eq '22.04') { @('libcurl4', 'libssl3') } else { @('libcurl4t64', 'libssl3t64') }
            $null = Invoke-Wsl ($guest + @('env', 'DEBIAN_FRONTEND=noninteractive', 'apt-get', 'install', '-y', '--no-install-recommends') + $dependencies + $libraries)
            $null = Invoke-Wsl ($guest + @('/usr/sbin/useradd', '--create-home', 'nubols-test'))
            $homePath = '/home/nubols-test'
            $null = Invoke-Wsl ($guest + @('mkdir', "$homePath/source", "$homePath/release"))
            $null = Invoke-Wsl ($guest + @('tar', '-xf', "$mount/source.tar", '-C', "$homePath/source"))
            $null = Invoke-Wsl ($guest + @('tar', '-xf', "$mount/release.tar", '-C', "$homePath/release"))
            $transferredHash = Invoke-Wsl ($guest + @('sha256sum', "$homePath/release/v$version/nubols-linux-x86_64.tar.gz"))
            if (($transferredHash -split '\s+')[0] -ne $archiveHash) { throw 'The WSL release archive checksum does not match.' }
            $null = Invoke-Wsl ($guest + @('chown', '-R', 'nubols-test:nubols-test', $homePath))
            $fixture = @('-d', $distro, '-u', 'nubols-test', '--cd', $homePath, '--exec',
                'python3', "$homePath/source/tests/compatibility/install_test.py", '--release', "$homePath/release")
            $null = Invoke-Wsl ($fixture + @('--output', "$homePath/fresh-install.json"))
            $fresh = Invoke-Wsl ($guest + @('cat', "$homePath/fresh-install.json")) | ConvertFrom-Json
            if ($fresh.status -ne 'passed' -or $fresh.version -ne $version -or
                $fresh.artifact_sha256 -ne $agentHash -or 'clean-install' -notin $fresh.checks) {
                throw 'Fresh-install evidence does not match the candidate.'
            }
            $null = Invoke-Wsl ($fixture + @('--previous', "$homePath/release/upgrade-fixture", '--output', "$homePath/installer.json"))
            $installer = Invoke-Wsl ($guest + @('cat', "$homePath/installer.json")) | ConvertFrom-Json
            if ($installer.status -ne 'passed' -or $installer.version -ne $version -or
                $installer.artifact_sha256 -ne $agentHash -or 'retained-session-after-upgrade-and-rollback' -notin $installer.checks) {
                throw 'Installer evidence does not match the candidate.'
            }
            $packages = Invoke-Wsl ($guest + @('dpkg-query', '-W') + $dependencies + $libraries)
            [ordered]@{ inputs = $inputs; kernel = $kernel; packages = $packages; fresh_install = $fresh; installer = $installer } |
                ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $attempt 'evidence.json')
        } finally {
            try {
                if ($importAttempted -and $distro -in @(Get-Distros)) {
                    $null = Invoke-Wsl @('--unregister', $distro)
                }
            } finally {
                if ($container -match '^[a-f0-9]{64}$') { $null = Invoke-Wsl ($base + @('docker', 'rm', $container)) }
                foreach ($name in 'rootfs.tar', 'source.tar', 'release.tar') {
                    $stagingFile = Join-Path $attempt $name
                    if (Test-Path -LiteralPath $stagingFile) { Remove-Item -LiteralPath $stagingFile }
                }
            }
        }
        $receipt = [ordered]@{
            status = 'passed'
            fingerprint = $fingerprint
            evidence_sha256 = Get-FileDigest (Join-Path $attempt 'evidence.json')
        }
        $receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $attempt 'receipt.tmp')
        Move-Item -LiteralPath (Join-Path $attempt 'receipt.tmp') -Destination (Join-Path $attempt 'receipt.json')
        Write-Output "Ubuntu ${target}: passed. Evidence in $attempt"
    } finally {
        $logPath = $null
        $lock.Dispose()
    }
}
