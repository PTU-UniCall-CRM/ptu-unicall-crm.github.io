# Run on the RTX 5070 PC, next to remote_ai_server.py and Modelfile.unicall:
#   powershell -ExecutionPolicy Bypass -File setup_rtx.ps1 -Token <REMOTE_AI_TOKEN from the UniCall PC's .env>
param([Parameter(Mandatory)][string]$Token, [string]$Target = "C:\UniCall_AI_Server")
$ErrorActionPreference = "Stop"
function Assert-Ok($what) { if ($LASTEXITCODE) { throw "$what failed" } }

if (-not (Test-Path "$Target\models\buzzasr_uzbek_ct2\model.bin")) { throw "The Uzbek speech model is missing in $Target\models" }
Set-Location $Target

# Slow part first, while the old server keeps running
python -c "from huggingface_hub import snapshot_download as s; s('mobiuslabsgmbh/faster-whisper-large-v3-turbo', local_dir='models/whisper_turbo_ct2')"
Assert-Ok "Speech model download"

if (Test-Path remote_ai_server.py) { Copy-Item remote_ai_server.py "remote_ai_server.$(Get-Date -Format yyyyMMdd_HHmmss).bak.py" }
Copy-Item "$PSScriptRoot\remote_ai_server.py", "$PSScriptRoot\Modelfile.unicall" $Target -Force

# No flash attention / q8_0 cache: with gemma4 they made Ollama hang on the first answer (29 Dec 2026). Clear them if an older run set them.
foreach ($old in "OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE") { [Environment]::SetEnvironmentVariable($old, $null, "User"); Remove-Item "env:$old" -ErrorAction SilentlyContinue }
$settings = @{ UNICALL_API_TOKEN = $Token; OLLAMA_KEEP_ALIVE = "-1" }
foreach ($name in $settings.Keys) {
  [Environment]::SetEnvironmentVariable($name, $settings[$name], "User")
  Set-Item "env:$name" $settings[$name]
}

Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
Get-Process "ollama*" -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
for ($i = 0; $i -lt 30; $i++) { try { $null = Invoke-RestMethod http://127.0.0.1:11434/api/version; break } catch { Start-Sleep 1 } }
ollama create unicall-local -f Modelfile.unicall
Assert-Ok "ollama create"

@"
@echo off
nvidia-smi -pl 180
cd /d "$Target"
start "" /min uvicorn remote_ai_server:app --host 0.0.0.0 --port 8000
"@ | Out-File -Encoding ascii "$([Environment]::GetFolderPath('Startup'))\start_ai_server.bat"
Start-Process uvicorn -ArgumentList "remote_ai_server:app --host 0.0.0.0 --port 8000" -WorkingDirectory $Target -WindowStyle Minimized

Write-Host "Loading the models..."
for ($i = 0; $i -lt 120; $i++) {
  try {
    $body = [Text.Encoding]::UTF8.GetBytes('{"message":"Salom","max_tokens":20}')
    $reply = Invoke-RestMethod http://127.0.0.1:8000/chat -Method Post -Headers @{ "X-API-Token" = $Token } -ContentType "application/json" -Body $body
    Write-Host "READY. Reply: $($reply.reply)" -ForegroundColor Green
    ollama ps
    nvidia-smi --query-gpu=memory.used,memory.total,temperature.gpu --format=csv
    exit 0
  } catch { Start-Sleep 1 }
}
throw "The server did not start. Run 'uvicorn remote_ai_server:app --port 8000' in $Target to see the error."
