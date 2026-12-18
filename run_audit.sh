#!/usr/bin/env bash
set -u
cd "$(dirname "$0")"
mkdir -p audit-results
R="audit-results"
{
  echo "AI Knowledge Assistant - auditoria local"
  date -Is
  python --version
  python -m pip freeze
} > "$R/environment.txt" 2>&1
python -m compileall -q app tests > "$R/compileall.log" 2>&1; echo $? > "$R/compileall.exit"
if command -v node >/dev/null 2>&1; then
  node --check frontend/js/app.js > "$R/frontend-syntax.log" 2>&1; echo $? > "$R/frontend-syntax.exit"
fi
python -m pytest -vv > "$R/pytest.log" 2>&1; echo $? > "$R/pytest.exit"
if [[ "${RUN_OPENAI_INTEGRATION:-0}" == "1" ]]; then
  python -m pytest -vv tests/test_chat_openai_integration.py > "$R/openai-integration.log" 2>&1
  echo $? > "$R/openai-integration.exit"
else
  echo "SKIPPED: set RUN_OPENAI_INTEGRATION=1 and provide OPENAI_API_KEY." > "$R/openai-integration.log"
fi
echo "Resultados guardados en $R. No compartas .env ni logs con secretos."
