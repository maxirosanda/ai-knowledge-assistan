# Paquete de auditoría local — AI Knowledge Assistant

Este paquete conserva el código, los tests, los requisitos y la documentación del ZIP recibido. **No modifica la aplicación ni agrega funcionalidades.** Agrega únicamente scripts para ejecutar y recopilar resultados de auditoría.

## Seguridad / contenido omitido

Por seguridad no se incluyeron `.env`, `.git`, entornos virtuales, bases SQLite, documentos cargados ni cachés. Se conserva `.env.example`. El `.env` original permanece en tu PC si ya lo tenés; no lo envíes junto con los resultados. Si necesitás compartir un log, revisá que no contenga tokens, claves, contraseñas, cookies ni datos privados.

## Windows 11 (recomendado)

1. Descomprimí el ZIP en una carpeta nueva.
2. Confirmá que Python 3.12 esté instalado: `py -3.12 --version`.
3. Abrí PowerShell en esa carpeta.
4. Instalá dependencias:
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
   ```
5. Copiá `.env.example` a `.env` solamente si no tenés ya tu `.env` válido. Completá las dos cuentas locales, hashes Argon2id y JWT. Para los tests unitarios, `tests/conftest.py` define credenciales temporales de test; no uses credenciales de producción para los tests.
6. Ejecutá:
   ```powershell
   .\run_audit.ps1
   ```
   Si PowerShell bloquea scripts, ejecutá en esa sesión `Set-ExecutionPolicy -Scope Process Bypass` y repetí.

El script también ejecuta la comprobación sintáctica del frontend si Node.js está instalado. No instala dependencias automáticamente ni realiza cambios en el código fuente.

## Integración OpenAI opcional

La prueba existente `tests/test_chat_openai_integration.py` requiere acceso a OpenAI y consume una pequeña cantidad de tokens. En PowerShell:
```powershell
$env:RUN_OPENAI_INTEGRATION = "1"
# La aplicación lee OPENAI_API_KEY desde .env
.\.venv\Scripts\python.exe -m pytest -vv tests/test_chat_openai_integration.py
```
No pegues la clave en el comando ni en un chat. Si falla por red, cuota, permisos o modelo, conservá el error redactado.

## Pinecone e iLovePDF

La suite incluida contiene pruebas unitarias con dobles/mocks para Pinecone, no una prueba de integración real completa. No se deben confundir con una verificación del servicio remoto. La auditoría de integración real de Pinecone/iLovePDF queda pendiente de diseñar/ejecutar de forma controlada; no se lanzan escrituras ni borrados sobre tu índice automáticamente.

## Qué enviarme

Comprimí únicamente la carpeta `audit-results` cuando termine y adjuntala aquí. Incluye `summary.txt`, `pytest.log` (o `pytest` en el script), `compileall`, versión de Python y frontend. Antes de enviarla, revisá los logs y eliminá cualquier dato sensible.

No hace falta volver a subir el código: ya tengo la versión auditada. Si hiciste cambios desde ese ZIP, sí enviame un nuevo ZIP sin `.env`, `.git` ni secretos.
