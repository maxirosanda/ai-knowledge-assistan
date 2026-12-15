"""Test configuration; credentials are generated only in the test process."""
import os
import sys
from pathlib import Path
from argon2 import PasswordHasher

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_hasher = PasswordHasher()
os.environ.update({
    "APP_ENV": "test", "APP_BASE_URL": "http://testserver",
    "AUTH_EDITOR_USERNAME": "test-editor", "AUTH_EDITOR_PASSWORD_HASH": _hasher.hash("editor-test-password"),
    "AUTH_LECTOR_USERNAME": "test-lector", "AUTH_LECTOR_PASSWORD_HASH": _hasher.hash("lector-test-password"),
    "JWT_SECRET_KEY": "test-only-secret-key-with-at-least-32-bytes",
    "AUTH_COOKIE_SECURE": "false", "AUTH_COOKIE_SAMESITE": "lax",
})
