# Read-only checks. No installs, password resets, service changes or elevation.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = Join-Path $env:LOCALAPPDATA 'PATRIK-AI\venv312\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw 'Existing PATRIK Python environment not found.' }
Write-Host '=== Python environment ==='
& $py --version
& $py -m pip check
if ($LASTEXITCODE -ne 0) { Write-Warning 'Dependency conflicts detected.' }
Write-Host '=== Portable regression tests ==='
& $py -m pytest -q tests/test_safety_patch.py tests/test_autonomous_engineer.py tests/test_engineer_plus.py
if ($LASTEXITCODE -ne 0) { Write-Warning 'Regression tests failed or pytest is missing.' }
Write-Host '=== Audio devices ==='
try { Get-PnpDevice -PresentOnly -Class AudioEndpoint,MEDIA | Format-Table Status, FriendlyName -AutoSize } catch { Write-Warning $_.Exception.Message }
Write-Host '=== Audio services ==='
try { Get-Service Audiosrv,AudioEndpointBuilder | Format-Table Status,Name,StartType -AutoSize } catch { Write-Warning $_.Exception.Message }
Write-Host '=== Camera and Bluetooth devices ==='
try { Get-PnpDevice -PresentOnly -Class Camera,Image,Bluetooth | Format-Table Status,Class,FriendlyName -AutoSize } catch { Write-Warning $_.Exception.Message }
Write-Host '=== Local AI models ==='
if (Get-Command ollama -ErrorAction SilentlyContinue) { ollama list; ollama ps } else { Write-Warning 'Ollama not found in PATH.' }
Write-Host '=== GPU ==='
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { nvidia-smi --query-gpu=name,memory.total,memory.used,temperature.gpu --format=csv } else { Write-Warning 'NVIDIA SMI not found.' }
Write-Host '=== Manual verification still required ==='
Write-Host 'Start PATRIK, log in, then use the tests listed in V5-RELEASE-NOTES.md. This script does not prove hardware or repair functionality.'
