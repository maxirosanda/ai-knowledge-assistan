"""Interactively generate an Argon2id password hash without echoing the password."""
from getpass import getpass
from argon2 import PasswordHasher

first = getpass("Nueva contraseña (no se mostrará): ")
second = getpass("Repetir contraseña: ")
if not first or first != second:
    raise SystemExit("Las contraseñas no coinciden o están vacías.")
print("Hash Argon2id para pegar en el .env local (no es la contraseña):")
print(PasswordHasher().hash(first))
