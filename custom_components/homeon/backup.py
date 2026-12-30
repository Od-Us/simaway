"""Sauvegarde et restauration de la configuration (survit à une réinstallation).

La configuration est écrite dans le dossier de configuration de Home Assistant
(``/config/homeon_sauvegarde.json``), hors du dossier de l'intégration : elle
n'est donc pas supprimée en désinstallant ou réinstallant HomeOn, et elle est
incluse dans les sauvegardes de Home Assistant. La version précédente est
conservée dans ``homeon_sauvegarde.precedente.json``.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.file import write_utf8_file

from .const import CONF_CONSTRAINTS, DEFAULTS, DEVICE_KEYS

_LOGGER = logging.getLogger(__name__)

BACKUP_FILE = "homeon_sauvegarde.json"
PREVIOUS_FILE = "homeon_sauvegarde.precedente.json"
BACKUP_FORMAT = "homeon-configuration"
BACKUP_VERSION = 1
LEGACY_DOMAIN = "simaway"  # ancien nom technique de l'intégration


def legacy_entry(hass: HomeAssistant) -> Any:
    """Entrée de l'ancienne intégration « simaway », si elle existe encore."""
    entries = hass.config_entries.async_entries(LEGACY_DOMAIN)
    return entries[0] if entries else None


def backup_path(hass: HomeAssistant, filename: str | None = None) -> Path:
    """Chemin d'un fichier de sauvegarde, forcément dans le dossier de configuration."""
    name = filename or BACKUP_FILE
    if os.path.basename(name) != name or not name.endswith(".json") or name.startswith("."):
        raise HomeAssistantError(f"Nom de fichier de sauvegarde invalide : {name}")
    return Path(hass.config.path(name))


def clean_options(options: dict[str, Any]) -> dict[str, Any]:
    """Ne garde que les réglages connus (ignore ce qui viendrait d'une autre version)."""
    return {key: value for key, value in options.items() if key in DEFAULTS}


def device_ids(options: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(e for key in DEVICE_KEYS for e in options.get(key) or []))


def missing_entities(hass: HomeAssistant, options: dict[str, Any]) -> list[str]:
    """Appareils de la sauvegarde inconnus de Home Assistant (renommés ou supprimés)."""
    registry = er.async_get(hass)
    return [
        entity_id
        for entity_id in device_ids(options)
        if hass.states.get(entity_id) is None and registry.async_get(entity_id) is None
    ]


def _read(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _validate(data: Any) -> dict[str, Any]:
    if (
        not isinstance(data, dict)
        or data.get("format") != BACKUP_FORMAT
        or not isinstance(data.get("options"), dict)
    ):
        raise HomeAssistantError("Ce fichier n'est pas une sauvegarde HomeOn")
    if int(data.get("version", 0)) > BACKUP_VERSION:
        raise HomeAssistantError("Sauvegarde créée par une version plus récente de HomeOn")
    return {**data, "options": clean_options(data["options"])}


async def async_read_backup(hass: HomeAssistant, filename: str | None = None) -> dict[str, Any] | None:
    """Lit une sauvegarde ; ``None`` s'il n'y en a pas."""
    path = backup_path(hass, filename)
    try:
        data = await hass.async_add_executor_job(_read, path)
    except (OSError, ValueError) as err:
        raise HomeAssistantError(f"Sauvegarde illisible ({path.name}) : {err}") from err
    return None if data is None else _validate(data)


def _write(path: Path, previous: Path, content: str) -> bool:
    if path.is_file():
        old = path.read_text(encoding="utf-8")
        try:
            if json.loads(old).get("options") == json.loads(content)["options"]:
                return False  # rien de changé
        except ValueError:
            pass
        write_utf8_file(previous, old, private=True)
    write_utf8_file(path, content, private=True)
    return True


async def async_write_backup(
    hass: HomeAssistant, options: dict[str, Any], version: str | None = None, filename: str | None = None
) -> Path:
    """Écrit la sauvegarde (l'ancienne version est gardée si la configuration a changé)."""
    path = backup_path(hass, filename)
    content = json.dumps(
        {
            "format": BACKUP_FORMAT,
            "version": BACKUP_VERSION,
            "integration_version": version,
            "created": dt_util.now().isoformat(timespec="seconds"),
            "options": clean_options(dict(options)),
        },
        ensure_ascii=False,
        indent=2,
    )
    try:
        written = await hass.async_add_executor_job(_write, path, Path(hass.config.path(PREVIOUS_FILE)), content)
    except OSError as err:
        raise HomeAssistantError(f"Impossible d'écrire la sauvegarde {path.name} : {err}") from err
    if written:
        _LOGGER.debug("Configuration sauvegardée dans %s", path)
    return path


def summary(hass: HomeAssistant, backup: dict[str, Any]) -> dict[str, str]:
    """Résumé lisible d'une sauvegarde (pour l'assistant de configuration)."""
    options = backup["options"]
    created = backup.get("created") or "?"
    try:
        created = dt_util.parse_datetime(created).strftime("%d/%m/%Y à %H:%M")  # type: ignore[union-attr]
    except (TypeError, ValueError, AttributeError):
        pass
    if backup.get("legacy"):
        source = (
            "configuration de l'ancienne intégration « simaway » (elle sera supprimée et ses entités "
            "remplacées par celles de HomeOn)"
        )
    else:
        source = f"fichier `{BACKUP_FILE}` du {created}"
    missing = missing_entities(hass, options)
    return {
        "source": source,
        "created": created,
        "devices": str(len(device_ids(options))),
        "constraints": str(len(options.get(CONF_CONSTRAINTS) or {})),
        "missing": ", ".join(missing) if missing else "aucun",
    }
