param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Smoke','Deploy')]
    [string]$Mode
)
$ErrorActionPreference = 'Stop'

function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) {
        throw "Docker command failed (exit $LASTEXITCODE)."
    }
}

function Test-Container([string]$Name) {
    $names = & docker ps -a --format '{{.Names}}'
    if ($LASTEXITCODE -ne 0) { throw 'Cannot access Docker.' }
    return ($names -contains $Name)
}

function Wait-Health([string]$Url, [string]$Version) {
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $health = Invoke-RestMethod -Uri $Url -Method Get -TimeoutSec 3
            if ($health.status -eq 'ok' -and $health.version -eq $Version) {
                Write-Host "Health check passed: $Url ($Version)"
                return
            }
        } catch {
            Write-Host 'Waiting for application...'
        }
        Start-Sleep -Seconds 2
    }
    throw "Health check failed: $Url"
}

if ([string]::IsNullOrWhiteSpace($env:IMAGE_TAG) -or [string]::IsNullOrWhiteSpace($env:APP_VERSION)) {
    throw 'IMAGE_TAG and APP_VERSION are required.'
}

if ($Mode -eq 'Smoke') {
    $name = "campusfix-smoke-$env:BUILD_NUMBER"
    if (Test-Container $name) { throw "Container already exists: $name" }
    try {
        Invoke-Docker run -d --name $name -p 127.0.0.1:8082:8000 $env:IMAGE_TAG
        Wait-Health 'http://127.0.0.1:8082/health' $env:APP_VERSION
        $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8082/' -UseBasicParsing -TimeoutSec 5
        if ($response.StatusCode -ne 200 -or $response.Content -notmatch 'CampusFix') {
            throw 'Homepage smoke test failed.'
        }
        Write-Host 'Smoke test passed.'
    } finally {
        if (Test-Container $name) { Invoke-Docker rm -f $name }
    }
    return
}

# Keep the previous container until the replacement passes health checks.
# Both deployments use the same named volume, but never run concurrently.
$name = 'campusfix'
$previous = 'campusfix-previous'
if (Test-Container $previous) {
    throw 'A previous rollback container already exists. Inspect it before deploying.'
}
Invoke-Docker volume create campusfix-data
$secretPath = 'C:\CampusFixSecrets'
$mountArgs = @()

if (
    (Test-Path "$secretPath\github-token.txt") -and
    (Test-Path "$secretPath\admin-key.txt")
) {
    $mountArgs = @(
        '--mount',
        "type=bind,source=$secretPath,target=/run/campusfix-secrets,readonly"
    )
}
$hadPrevious = Test-Container $name
$renamed = $false
$attemptedNew = $false
try {
    if ($hadPrevious) {
        Invoke-Docker stop $name
        try {
            Invoke-Docker rename $name $previous
            $renamed = $true
        } catch {
            Invoke-Docker start $name
            throw
        }
    }
    $attemptedNew = $true
    Invoke-Docker run -d --name $name --restart unless-stopped -p 127.0.0.1:8081:8000 -v campusfix-data:/app/data @mountArgs $env:IMAGE_TAG
    Wait-Health 'http://127.0.0.1:8081/health' $env:APP_VERSION
} catch {
    if ($attemptedNew -and (Test-Container $name)) {
        Invoke-Docker logs --tail 30 $name
        Invoke-Docker rm -f $name
    }
    if ($renamed) {
        Invoke-Docker rename $previous $name
        Invoke-Docker start $name
        Write-Host 'Previous container restarted after unsuccessful deployment.'
    }
    throw
}
if ($renamed) {
    try { Invoke-Docker rm $previous }
    catch { Write-Warning 'Deployment passed, but the stopped previous container needs manual cleanup.' }
}
Write-Host "CampusFix deployed: http://127.0.0.1:8081/"
