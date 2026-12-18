$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$Results = Join-Path $Root "audit-results"
New-Item -ItemType Directory -Force -Path $Results | Out-Null
$Summary = Join-Path $Results "summary.txt"
"AI Knowledge Assistant - auditoria local" | Set-Content $Summary
"Fecha: $(Get-Date -Format o)" | Add-Content $Summary
"Python:" | Add-Content $Summary
py -3.12 --version 2>&1 | Tee-Object -FilePath (Join-Path $Results "python-version.txt") | Add-Content $Summary

function Run-Check($Name, $Command, $Args) {
    $Log = Join-Path $Results ($Name + ".log")
    "===== $Name =====" | Add-Content $Summary
    & $Command @Args 2>&1 | Tee-Object -FilePath $Log | Add-Content $Summary
    $Code = $LASTEXITCODE
    "EXIT_CODE=$Code" | Add-Content $Summary
    Write-Host "$Name -> exit $Code"
}
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "No existe .venv. Creando entorno con Python 3.12..."
    py -3.12 -m venv .venv
}
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    "BLOCKED: no se encontró Python 3.12 / entorno virtual." | Add-Content $Summary
    Write-Host "Instalá Python 3.12 y volvé a ejecutar."
    exit 2
}
Run-Check "pip-freeze" $Py @("-m","pip","freeze")
Run-Check "compileall" $Py @("-m","compileall","-q","app","tests")
if (Get-Command node -ErrorAction SilentlyContinue) {
    Run-Check "frontend-syntax" "node" @("--check","frontend/js/app.js")
} else {
    "BLOCKED: Node.js no está instalado; se omitió node --check." | Add-Content $Summary
}
Run-Check "pytest" $Py @("-m","pytest","-vv")
if ($env:RUN_OPENAI_INTEGRATION -eq "1") {
    if ($env:OPENAI_API_KEY) {
        Run-Check "openai-integration" $Py @("-m","pytest","-vv","tests/test_chat_openai_integration.py")
    } else {
        "BLOCKED: RUN_OPENAI_INTEGRATION=1 pero OPENAI_API_KEY no está definida en el entorno." | Add-Content $Summary
    }
} else {
    "BLOCKED/SKIPPED: integración OpenAI no solicitada. Para habilitar: `$env:RUN_OPENAI_INTEGRATION='1'` (la clave se lee de .env por la app)." | Add-Content $Summary
}
Write-Host "`nAuditoría terminada. Revisá $Summary"
Write-Host "No compartas .env ni logs que contengan secretos."
