import pytest
from pydantic import ValidationError

from app.core.config import Settings


def _auth_settings(**overrides):
    values = {
        "app_env": "test",
        "auth_editor_username": "editor",
        "auth_editor_password_hash": "$argon2id$editor-hash",
        "auth_lector_username": "lector",
        "auth_lector_password_hash": "$argon2id$lector-hash",
        "jwt_secret_key": "test-secret-key-with-at-least-32-bytes",
    }
    values.update(overrides)
    return values


def test_embedding_dimension_accepts_env_string_1536():
    settings = Settings(_env_file=None, **_auth_settings(openai_embedding_dimension="1536"))
    assert settings.openai_embedding_dimension == 1536
    assert isinstance(settings.openai_embedding_dimension, int)


def test_embedding_dimension_rejects_values_other_than_1536():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **_auth_settings(openai_embedding_dimension="3072"))
