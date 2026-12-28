# Builds the signed Munshi Android app (android/) and puts it where Settings → Phone app offers it
# for download: <data dir>\app\munshi.apk.
#
# Runs the unit tests and Android lint first; any failure stops the build. Signs with a release
# key you create yourself (see android/README.md) that stays outside the repo. Its password is
# read from the OS credential store (service "Munshi-Android") and only passed to Gradle through
# environment variables.
#
# Back up the key file and its password: updates to the installed app must be signed with the
# same key.
#
# $env:ANDROID_TOOLS is a folder holding jdk17, sdk, gradle-8.9 and keys (default: ~\android-tools).
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'env.ps1')

$tools = if ($env:ANDROID_TOOLS) { $env:ANDROID_TOOLS } else { Join-Path $HOME 'android-tools' }
$env:JAVA_HOME = "$tools\jdk17"
$env:ANDROID_HOME = "$tools\sdk"
$env:GRADLE_USER_HOME = "$tools\gradle-home"
$env:Path = "$env:JAVA_HOME\bin;$env:Path"
$keystore = "$tools\keys\munshi-release.p12"
if (-not (Test-Path $keystore)) { throw "release keystore missing: $keystore" }

$backend = Join-Path $PSScriptRoot '..\..\backend'
$password = & uv run --no-sync --project $backend python -c "import keyring,sys; p=keyring.get_password('Munshi-Android','release-keystore'); sys.stdout.write(p or '')"
if (-not $password) { throw 'release keystore password not found in the Credential Manager' }

$env:MUNSHI_KEYSTORE = $keystore
$env:MUNSHI_KEYSTORE_PASSWORD = $password
$env:MUNSHI_KEY_PASSWORD = $password
Push-Location (Join-Path $PSScriptRoot '..\..\android')
try {
    & "$tools\gradle-8.9\bin\gradle.bat" --no-daemon --console=plain testReleaseUnitTest lintRelease assembleRelease
    if ($LASTEXITCODE) { throw 'Android build failed' }
} finally {
    Pop-Location
    Remove-Item Env:MUNSHI_KEYSTORE_PASSWORD, Env:MUNSHI_KEY_PASSWORD -ErrorAction SilentlyContinue
}

$apk = Join-Path $PSScriptRoot '..\..\android\app\build\outputs\apk\release\app-release.apk'
$apksigner = Get-ChildItem "$tools\sdk\build-tools" -Directory | Sort-Object Name | Select-Object -Last 1
& "$($apksigner.FullName)\apksigner.bat" verify --verbose --print-certs $apk
if ($LASTEXITCODE) { throw 'signature check failed' }

. (Join-Path $PSScriptRoot 'env.ps1')
$dataDir = $script:DataDir
New-Item -ItemType Directory -Force (Join-Path $dataDir 'app') | Out-Null
Copy-Item $apk (Join-Path $dataDir 'app\munshi.apk') -Force
Write-Host "Signed app ready: $(Join-Path $dataDir 'app\munshi.apk')"
Write-Host "SHA-256 of the file: $((Get-FileHash $apk -Algorithm SHA256).Hash)"
