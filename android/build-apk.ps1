param([string]$DistDir = '')
$ErrorActionPreference = 'Stop'
$androidDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$sdkDir = Join-Path $androidDir 'sdk'
$gradle = Join-Path $androidDir 'gradlew.bat'
if (-not (Test-Path $gradle)) { throw "Gradle wrapper not found. See 'Build the Android app' in README.md." }
if (-not (Test-Path (Join-Path $sdkDir 'platforms\android-35\android.jar'))) { throw "Android SDK platform 35 is missing. See 'Build the Android app' in README.md." }
if (-not $env:JAVA_HOME -or $env:JAVA_HOME -match 'jdk-26') {
    $compatibleJava = Get-ChildItem 'C:\Program Files\Java\jdk-21*','C:\Program Files\Eclipse Adoptium\jdk-21*' -Directory -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($compatibleJava) { $env:JAVA_HOME = $compatibleJava.FullName }
}
if ($env:JAVA_HOME) { $env:PATH = (Join-Path $env:JAVA_HOME 'bin') + ';' + $env:PATH }
$env:ANDROID_HOME = $sdkDir
$env:ANDROID_SDK_ROOT = $sdkDir
Push-Location $androidDir
try { & $gradle --no-daemon assembleRelease; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }
finally { Pop-Location }
$releaseApk = Join-Path $androidDir 'app\build\outputs\apk\release\app-release.apk'
if (-not (Test-Path -LiteralPath $releaseApk)) { throw "Release APK was not created: $releaseApk" }
# The APK goes to the same dist folder as the Windows builds (dist\PasSend-android-release.apk).
$outDir = if ($DistDir) { $DistDir } else { Join-Path (Split-Path -Parent $androidDir) 'dist' }
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$distApk = Join-Path $outDir 'PasSend-android-release.apk'
Copy-Item -LiteralPath $releaseApk -Destination $distApk -Force
Write-Host "Release APK: $distApk"
