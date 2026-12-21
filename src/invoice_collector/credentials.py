"""Identifiants facultatifs, stockés dans le Gestionnaire d'identification Windows (jamais en clair)."""
from __future__ import annotations

import getpass

import keyring
from keyring.errors import KeyringError

SERVICE = "InvoiceCollector"


def get(site: str) -> tuple[str, str] | None:
    try:
        user = keyring.get_password(SERVICE, f"{site}:user")
        pwd = keyring.get_password(SERVICE, f"{site}:password")
    except KeyringError:
        return None
    return (user, pwd) if user and pwd else None


def prompt_and_store(site: str) -> None:
    print(f"Identifiants pour « {site} » (enregistrés dans le Gestionnaire d'identification Windows).")
    user = input("Identifiant (e-mail ou numéro) : ").strip()
    pwd = getpass.getpass("Mot de passe (non affiché) : ")
    keyring.set_password(SERVICE, f"{site}:user", user)
    keyring.set_password(SERVICE, f"{site}:password", pwd)
    print("Enregistré.")


def clear(site: str) -> None:
    for k in ("user", "password"):
        try:
            keyring.delete_password(SERVICE, f"{site}:{k}")
        except KeyringError:
            pass
    print(f"Identifiants de « {site} » supprimés.")
