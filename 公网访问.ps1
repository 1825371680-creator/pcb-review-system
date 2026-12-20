param([ValidateSet('Start','Status','Stop')][string]$Action='Start')
$ErrorActionPreference='Stop'
$root=Join-Path $env:LOCALAPPDATA 'PCBReviewShare'
$info=Join-Path $root '访问信息.txt'
$statePath=Join-Path $root 'sessions.json'
$origin='http://127.0.0.1:8000'
$proxy='http://127.0.0.1:18080'
$caddy=Join-Path $root 'tools\caddy.exe'
$ssh=(Get-Command ssh.exe -CommandType Application | Select-Object -First 1).Source

function Find-OwnedProcess($record,[string]$expectedPath) {
    if (!$record) { return }
    $process=Get-Process -Id $record.id -ErrorAction SilentlyContinue
    if ($process -and $process.Path -eq $expectedPath -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $record.time) { $process }
}

function Record-Process($process) {
    return @{id=$process.Id; time=$process.StartTime.ToUniversalTime().Ticks.ToString()}
}

function Launch([string]$exe,[string]$arguments,[string]$tag) {
    Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden -WorkingDirectory $root -RedirectStandardError (Join-Path $root "$tag.err.log") -RedirectStandardOutput (Join-Path $root "$tag.out.log") -PassThru
}

function Get-PublishedUrl {
    $logPath=Join-Path $root 'tunnel.out.log'
    $pattern='tunneled with tls termination,\s*(https://(?:[a-z0-9-]+\.)+(?:lhr\.life|lhr\.rocks|localhost\.run))\b'
    $line=Select-String -LiteralPath $logPath -Pattern $pattern -ErrorAction SilentlyContinue | Select-Object -Last 1
    if ($line) { $line.Matches[0].Groups[1].Value }
}

$guard=[Threading.Mutex]::new($false,'Local\PCBReviewShareControl')
if (!$guard.WaitOne(1200)) { throw '共享管理操作正在进行。' }
try {
    $old=if (Test-Path -LiteralPath $statePath) { Get-Content -Raw -Encoding UTF8 -LiteralPath $statePath | ConvertFrom-Json }
    $gatewayProcess=Find-OwnedProcess $old.gateway $caddy
    $tunnelProcess=Find-OwnedProcess $old.tunnel $ssh
    if ($Action -ne 'Stop' -and $gatewayProcess -and $tunnelProcess -and $old.url) {
        $latest=Get-PublishedUrl
        if ($latest -and $latest -ne $old.url) {
            $lines=Get-Content -LiteralPath $info -Encoding UTF8
            $lines[0]="公网地址 $latest/"
            $lines | Set-Content -LiteralPath $info -Encoding UTF8
            $old.url=$latest
            $old | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
        }
        Write-Output $old.url
        Write-Output $info
        return
    }
    if ($Action -eq 'Status') { Write-Output '公网入口未运行。'; return }
    foreach ($process in @($tunnelProcess,$gatewayProcess)) {
        if ($process) { $process.Kill(); $null=$process.WaitForExit(5000) }
    }
    if ($Action -eq 'Stop') {
        if (Test-Path -LiteralPath $info) { Set-Content -LiteralPath $info -Value '公网共享已关闭。' -Encoding UTF8 }
        Write-Output '公网共享已关闭，本地应用继续运行。'
        return
    }
    if (!(Test-Path -LiteralPath $caddy)) { throw "请先按 README 在 $root\tools 安装 caddy.exe。" }
    $health=curl.exe --noproxy '*' -fsS --max-time 4 "$origin/api/health" | ConvertFrom-Json
    if ($health.status -ne 'ok' -or !$health.config_hash) { throw '请先在项目目录启动 app.py。' }
    if (Get-NetTCPConnection -LocalPort 18080 -State Listen -ErrorAction SilentlyContinue) { throw '本机端口 18080 已占用。' }
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    icacls.exe $root '/inheritance:r' '/grant:r' ("*"+$sid+':(OI)(CI)F') '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw '共享目录访问控制设置失败。' }
    $secret=New-Object byte[] 18
    $rng=[Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($secret) } finally { $rng.Dispose() }
    $password=[Convert]::ToBase64String($secret).Replace('+','-').Replace('/','_')
    $hash=$password | & $caddy hash-password
    if ($LASTEXITCODE -ne 0 -or $hash -notmatch '^\$2') { throw '无法创建认证配置。' }
    $realm='PCBReview-' + [guid]::NewGuid().ToString('N').Substring(0,12)
    $config=@"
{
    admin off
    auto_https off
    persist_config off
}
http://:18080 {
    bind 127.0.0.1
    basic_auth bcrypt $realm {
        review $hash
    }
    reverse_proxy $origin {
        header_up -Authorization
    }
}
"@
    [IO.File]::WriteAllText((Join-Path $root 'Caddyfile'),$config)
    $state=@{}
    try {
        $gatewayProcess=Launch $caddy 'run --config Caddyfile --adapter caddyfile' 'gateway'
        $state.gateway=Record-Process $gatewayProcess
        $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
        for ($i=0;$i -lt 20;$i++) {
            $code=curl.exe --noproxy '*' -s -o NUL -w '%{http_code}' --max-time 2 "$proxy/api/health"
            if ($code -eq '401' -or $gatewayProcess.HasExited) { break }
            Start-Sleep -Milliseconds 250
        }
        if ($code -ne '401' -or $gatewayProcess.HasExited) { throw '本机认证代理未通过匿名访问检查。' }
        $options='-F none -T -a -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityFile=none -o IdentityAgent=none -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=pcb_known_hosts -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes -o ConnectTimeout=10'
        $tunnelProcess=Launch $ssh "$options -R 80:127.0.0.1:18080 nokey@localhost.run" 'tunnel'
        $state.tunnel=Record-Process $tunnelProcess
        $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
        $url=$null
        for ($i=0;$i -lt 120;$i++) {
            if ($tunnelProcess.HasExited) { break }
            $url=Get-PublishedUrl
            if ($url) { break }
            Start-Sleep -Milliseconds 500
        }
        if (!$url) { throw "隧道未就绪，详情见 $root\tunnel.err.log" }
        $state.url=$url
        $state.realm=$realm
        $state | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
        @("公网地址 $url/","账号 review","口令 $password") | Set-Content -LiteralPath $info -Encoding UTF8
        Write-Output "$url/"
        Write-Output $info
    } catch {
        foreach ($process in @($tunnelProcess,$gatewayProcess)) {
            if ($process -and !$process.HasExited) { $process.Kill(); $null=$process.WaitForExit(5000) }
        }
        throw
    }
} finally { $guard.ReleaseMutex(); $guard.Dispose() }
