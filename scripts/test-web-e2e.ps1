<#
.SYNOPSIS
    Run isolated end-to-end real-browser tests for the StoryAudiobook local web UI.

.DESCRIPTION
    Starts ephemeral 127.0.0.1:0 HTTP servers over temporary directories only.
    Never touches a live :8765 instance, Documents\StoryAudiobook, Windows Registry,
    Windows Credential Manager, or external AI/TTS services.

.PARAMETER PythonPath
    Path to the Python executable. Defaults to <repo>\.venv\Scripts\python.exe.

.PARAMETER ChromeBin
    Optional path to chrome.exe or msedge.exe. Also honors $env:CHROME_BIN.

.PARAMETER Filter
    Optional pytest -k expression to run a subset of tests.

.PARAMETER ArtifactDir
    Optional directory for bounded milestone and failure screenshots (outside the repo).

.PARAMETER IncludeHttpRegression
    Also run the Studio, project HTTP, and local voice installer API regressions.
#>
[CmdletBinding()]
param(
    [string]$PythonPath = "",
    [string]$ChromeBin = "",
    [string]$Filter = "",
    [string]$ArtifactDir = "",
    [switch]$IncludeHttpRegression
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot

function Write-Step {
    param([string]$Message)
    Write-Host "[web-e2e] $Message" -ForegroundColor Cyan
}

function Fail-Prereq {
    param([string]$Message)
    Write-Error "[web-e2e] ERROR: $Message"
    exit 1
}

function Resolve-BrowserBinary {
    param([string]$ExplicitPath)

    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        if (-not (Test-Path -LiteralPath $ExplicitPath -PathType Leaf)) {
            Fail-Prereq "Specified -ChromeBin does not exist: $ExplicitPath"
        }
        return (Resolve-Path -LiteralPath $ExplicitPath).Path
    }

    if (-not [string]::IsNullOrWhiteSpace($env:CHROME_BIN)) {
        if (-not (Test-Path -LiteralPath $env:CHROME_BIN -PathType Leaf)) {
            Fail-Prereq "CHROME_BIN points to a missing file: $($env:CHROME_BIN)"
        }
        return (Resolve-Path -LiteralPath $env:CHROME_BIN).Path
    }

    $candidates = @(
        "C:\Program Files\Google\Chrome\Application\chrome.exe",
        "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }

    foreach ($cmdName in @("chrome", "msedge", "chromium")) {
        $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
        if ($null -ne $cmd -and -not [string]::IsNullOrWhiteSpace($cmd.Source)) {
            return $cmd.Source
        }
    }

    Fail-Prereq "Chrome or Microsoft Edge not found. Install Chrome/Edge or pass -ChromeBin / set CHROME_BIN."
}

# 1. Resolve Python (.venv default)
if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $PythonPath = Join-Path $RepoRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    Fail-Prereq "Python executable not found at '$PythonPath'. Create .venv or pass -PythonPath."
}
$ResolvedPython = (Resolve-Path -LiteralPath $PythonPath).Path

# Verify Python can import pytest and story_audiobook
& $ResolvedPython -c "import pytest, story_audiobook" 2>$null
if ($LASTEXITCODE -ne 0) {
    Fail-Prereq "Python at '$ResolvedPython' cannot import pytest and story_audiobook. Run: $ResolvedPython -m pip install -e .[dev]"
}

# 2. Check Node.js >= 22 and native WebSocket
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if ($null -eq $nodeCmd) {
    Fail-Prereq "Node.js >= 22 is required on PATH for native CDP WebSocket E2E checks."
}
$nodeCheckOutput = & $nodeCmd.Source -e "const major = Number(process.versions.node.split('.')[0]); if (major < 22 || typeof WebSocket !== 'function') { process.exit(2); } console.log(process.version);" 2>&1
if ($LASTEXITCODE -ne 0) {
    Fail-Prereq "Node.js v22+ with native WebSocket is required (check output: $nodeCheckOutput)."
}
$nodeVersion = ($nodeCheckOutput | Out-String).Trim()

# 3. Check installed Chrome/Edge
$ResolvedChrome = Resolve-BrowserBinary -ExplicitPath $ChromeBin

Write-Step "RepoRoot: $RepoRoot"
Write-Step "Python:   $ResolvedPython"
Write-Step "Node:     $nodeVersion (native WebSocket OK)"
Write-Step "Browser:  $ResolvedChrome"

# 4. JS syntax checks (frontend web assets + E2E CDP scripts)
$jsFiles = [System.Collections.Generic.List[string]]@(
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\i18n.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\i18n-shell.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\i18n-workspace.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\i18n-settings.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\i18n-reader.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\sakuga-fx.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\sakuga-feedback.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\slider.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\button.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\toast.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\tabs.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\progress.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-core.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-button.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-select.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-toggle.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-checkbox.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-slider.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-progress.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-input.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-toast.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\sakuga-tabs.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\components\demo.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\phase-translation.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\phase-voices.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\reader.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\player.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\app.js"),
    (Join-Path $RepoRoot "src\story_audiobook\web\assets\omni-batch.js"),
    (Join-Path $RepoRoot "tests\e2e\cdp_harness.mjs"),
    (Join-Path $RepoRoot "tests\e2e\sakuga_vfx_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\sakuga_components_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\sakuga_progress_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\sakuga_frame_sheets.mjs"),
    (Join-Path $RepoRoot "tests\e2e\sakuga_visual_acceptance.mjs"),
    (Join-Path $RepoRoot "tests\e2e\web_journeys_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\reader_and_settings_a11y_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\merged_export_and_drawers.mjs"),
    (Join-Path $RepoRoot "tests\e2e\tts_install_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\i18n_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\omni_preset_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\omni_batch_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\settings_voice_preload_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\settings_two_tab_run_pin_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\multilingual_workflow_check.mjs"),
    (Join-Path $RepoRoot "tests\e2e\espeak_settings_check.mjs")
)
# Also include any additional web component scripts (e.g. sakuga-action.js, sakuga-choice-row.js)
$componentsDir = Join-Path $RepoRoot "src\story_audiobook\web\assets\components"
if (Test-Path -LiteralPath $componentsDir -PathType Container) {
    foreach ($extraJs in (Get-ChildItem -LiteralPath $componentsDir -Filter "*.js" -File | Sort-Object Name)) {
        if (-not $jsFiles.Contains($extraJs.FullName)) {
            $jsFiles.Add($extraJs.FullName)
        }
    }
}
Write-Step "Checking JavaScript syntax ($($jsFiles.Count) files)..."
foreach ($jsFile in $jsFiles) {
    if (-not (Test-Path -LiteralPath $jsFile -PathType Leaf)) {
        Fail-Prereq "Expected JavaScript file missing: $jsFile"
    }
    & $nodeCmd.Source --check $jsFile
    if ($LASTEXITCODE -ne 0) {
        Write-Error "[web-e2e] node --check failed for $jsFile"
        exit $LASTEXITCODE
    }
}

# 5. Prepare isolated env + temp JUnit report and run pytest from RepoRoot
$junitXml = Join-Path ([IO.Path]::GetTempPath()) ("story-web-e2e-" + [Guid]::NewGuid().ToString("N") + ".xml")
$prevRequireBrowser = $env:STORY_E2E_REQUIRE_BROWSER
$prevChromeBin = $env:CHROME_BIN
$prevArtifactDir = $env:STORY_E2E_ARTIFACT_DIR

$testTargets = @(
    "tests/test_web_e2e.py",
    "tests/test_web_export_and_drawers.py",
    "tests/test_reader_and_settings_a11y.py",
    "tests/test_tts_install_ui.py",
    "tests/test_omni_preset_ui.py",
    "tests/test_omni_batch_ui.py",
    "tests/test_settings_voice_preload.py",
    "tests/test_studio_i18n_e2e.py",
    "tests/test_multilingual_ui.py",
    "tests/test_sakuga_vfx.py",
    "tests/test_sakuga_visual_acceptance.py"
)
if ($IncludeHttpRegression) {
    $testTargets += @(
        "tests/test_web.py",
        "tests/test_web_studio.py",
        "tests/test_web_media_pinning.py",
        "tests/test_web_run_recovery.py",
        "tests/test_web_tts_install.py",
        "tests/test_web_i18n.py",
        "tests/test_web_omni_presets.py",
        "tests/test_web_omni_preset_crud.py",
        "tests/test_lazy_voice_catalog.py",
        "tests/test_edition_exports_and_media.py",
        "tests/test_espeak_tts.py"
    )
}

$pytestArgs = @("-m", "pytest", "-v", "-rs", "--junitxml=$junitXml") + $testTargets
if (-not [string]::IsNullOrWhiteSpace($Filter)) {
    $pytestArgs += @("-k", $Filter)
}

$pytestExit = 1
Push-Location $RepoRoot
try {
    $env:STORY_E2E_REQUIRE_BROWSER = "1"
    $env:CHROME_BIN = $ResolvedChrome
    if (-not [string]::IsNullOrWhiteSpace($ArtifactDir)) {
        if (-not (Test-Path -LiteralPath $ArtifactDir)) {
            New-Item -ItemType Directory -Path $ArtifactDir -Force | Out-Null
        }
        $env:STORY_E2E_ARTIFACT_DIR = (Resolve-Path -LiteralPath $ArtifactDir).Path
        Write-Step "Artifacts: $($env:STORY_E2E_ARTIFACT_DIR)"
    }

    Write-Step "Running pytest: $($testTargets -join ' ')"
    & $ResolvedPython @pytestArgs
    $pytestExit = $LASTEXITCODE

    if ($pytestExit -ne 0) {
        Write-Host "[web-e2e] FAILED (pytest exit code $pytestExit)." -ForegroundColor Red
        exit $pytestExit
    }

    if (-not (Test-Path -LiteralPath $junitXml -PathType Leaf)) {
        Write-Error "[web-e2e] Expected JUnit XML report missing: $junitXml"
        exit 1
    }

    [xml]$report = Get-Content -LiteralPath $junitXml -Encoding UTF8
    $suites = @($report.SelectNodes("//testsuite"))
    $totalTests = 0
    $totalFailures = 0
    $totalErrors = 0
    $totalSkipped = 0
    foreach ($suite in $suites) {
        $totalTests += [int]$suite.GetAttribute("tests")
        $totalFailures += [int]$suite.GetAttribute("failures")
        $totalErrors += [int]$suite.GetAttribute("errors")
        $totalSkipped += [int]$suite.GetAttribute("skipped")
    }

    if ($totalTests -le 0) {
        Write-Error "[web-e2e] Zero tests executed (refusing silent pass)."
        exit 1
    }
    if ($totalFailures -gt 0 -or $totalErrors -gt 0) {
        Write-Error "[web-e2e] Test failures detected (failures=$totalFailures, errors=$totalErrors)."
        exit 1
    }
    if ($totalSkipped -gt 0) {
        Write-Error "[web-e2e] $totalSkipped test(s) were skipped (refusing silent skip of browser E2E checks)."
        exit 1
    }

    Write-Step "PASSED: $totalTests test(s), 0 failed, 0 skipped."
}
finally {
    Pop-Location
    if ($null -eq $prevRequireBrowser) {
        Remove-Item Env:STORY_E2E_REQUIRE_BROWSER -ErrorAction SilentlyContinue
    } else {
        $env:STORY_E2E_REQUIRE_BROWSER = $prevRequireBrowser
    }
    if ($null -eq $prevChromeBin) {
        Remove-Item Env:CHROME_BIN -ErrorAction SilentlyContinue
    } else {
        $env:CHROME_BIN = $prevChromeBin
    }
    if ($null -eq $prevArtifactDir) {
        Remove-Item Env:STORY_E2E_ARTIFACT_DIR -ErrorAction SilentlyContinue
    } else {
        $env:STORY_E2E_ARTIFACT_DIR = $prevArtifactDir
    }
    if (Test-Path -LiteralPath $junitXml -PathType Leaf) {
        Remove-Item -LiteralPath $junitXml -Force -ErrorAction SilentlyContinue
    }
}

exit 0
