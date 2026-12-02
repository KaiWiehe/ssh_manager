"""Transfer a restart template and exact direct SSH targets between installations."""
from __future__ import annotations

from copy import deepcopy
import json
import subprocess
import unicodedata
import uuid

from .constants import _APP_PREFIX
from .models import Session
from .port_checks import target as validate_host_port
from .restart_runtime import _ssh_args
from .restart_templates import resolve_targets, validate_library, validate_template
from .storage import atomic_write_text


FORMAT = "ssh-manager-restart-template"
MAX_BYTES = 16 * 1024 * 1024
TEMPLATE_FIELDS = ("name", "mode", "on_error", "max_parallel", "reboot_timeout", "service_timeout",
                   "password_per_connection", "color")


def _display_name(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 1024
            or any(unicodedata.category(char) in {"Cc", "Cs"} or unicodedata.bidirectional(char) in {"LRO", "RLO"}
                   for char in value)):
        raise ValueError("Ungültiger Server- oder Ordnername in der Vorlagendatei.")
    return value


def _portable_endpoint(session, user):
    if session.ssh_fixed_endpoint:
        return validate_host_port(session.hostname, session.port)
    args = _ssh_args(session, user, strict=True)
    try:
        result = subprocess.run([args[0], "-G", *args[1:]], stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=8,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        fields = dict(line.split(None, 1) for line in result.stdout.splitlines() if len(line.split(None, 1)) == 2)
        host, port = validate_host_port(fields.get("hostname"), fields.get("port"))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f"{session.display_name}: Effektives SSH-Ziel konnte nicht ermittelt werden.") from error
    if fields.get("user") != user:
        raise ValueError(f"{session.display_name}: Der effektive SSH-Benutzer stimmt nicht mit der Vorlage überein.")
    for option in ("proxyjump", "proxycommand", "hostkeyalias"):
        if fields.get(option, "none").casefold() != "none":
            raise ValueError(f"{session.display_name}: Die SSH-Option {option} benötigt lokale Konfiguration. "
                             "Diese Verbindung kann nicht als direktes Ziel übertragen werden.")
    return host, port


def build_transfer(template, sessions):
    template = validate_template(template, runnable=True)
    targets = []
    for session, user, checks in resolve_targets(template, sessions):
        host, port = _portable_endpoint(session, user)
        targets.append({"name": session.display_name, "folders": list(session.folder_path),
                        "host": host, "port": port, "user": user, "checks": checks})
    return validate_transfer({"format": FORMAT, "schema": 1,
                              "template": {field: template[field] for field in TEMPLATE_FIELDS if field in template},
                              "targets": targets})


def validate_transfer(value):
    if (not isinstance(value, dict) or value.get("format") != FORMAT
            or type(value.get("schema")) is not int or value["schema"] != 1):
        raise ValueError("Die Datei ist keine unterstützte SSH-Manager-Neustart-Vorlage.")
    settings, raw_targets = value.get("template"), value.get("targets")
    if not isinstance(settings, dict) or not isinstance(raw_targets, list) or not 1 <= len(raw_targets) <= 1000:
        raise ValueError("Die Datei benötigt eine Vorlage mit 1 bis 1000 Servern.")
    template = {field: settings[field] for field in TEMPLATE_FIELDS if field in settings}
    _display_name(template.get("name"))
    template.update(id="transfer", targets=[])
    targets = []
    for index, row in enumerate(raw_targets):
        if not isinstance(row, dict):
            raise ValueError(f"Ungültiger Server in Zeile {index + 1}.")
        name = _display_name(row.get("name"))
        folders = row.get("folders", [])
        if not isinstance(folders, list) or len(folders) > 100 or any("/" in _display_name(p) for p in folders):
            raise ValueError(f"{name}: Ungültiger Verbindungsordner.")
        host, port = validate_host_port(row.get("host"), row.get("port"))
        user = row.get("user")
        template["targets"].append({"key": str(index), "label": name, "user": user, "checks": row.get("checks", [])})
        targets.append({"name": name, "folders": list(folders), "host": host, "port": port})
    checked = validate_template(template, runnable=True)
    for target, row in zip(targets, checked["targets"], strict=True):
        target.update(user=row["user"], checks=row["checks"])
    return {"format": FORMAT, "schema": 1,
            "template": {field: checked[field] for field in TEMPLATE_FIELDS if field in checked}, "targets": targets}


def read_transfer(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Die Vorlagendatei ist größer als 16 MiB.")
    try:
        return validate_transfer(json.loads(raw.decode("utf-8-sig")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Die Vorlagendatei enthält kein gültiges UTF-8-JSON.") from error


def write_transfer(path, transfer):
    data = json.dumps(validate_transfer(transfer), ensure_ascii=False, indent=2) + "\n"
    if len(data.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Die Vorlagendatei wäre größer als 16 MiB.")
    atomic_write_text(path, data)


def prepare_import(transfer, library):
    """Assign fresh local IDs, with a name unique in the current library."""
    library = deepcopy(library)
    item = deepcopy(transfer["template"])
    name = item["name"]
    names = {existing["name"].casefold() for existing in library["items"]}
    for number in range(1, len(names) + 2):
        if item["name"].casefold() not in names:
            break
        suffix = " (Import)" if number == 1 else f" (Import {number})"
        item["name"] = name[:200 - len(suffix)] + suffix
    item.update(id=uuid.uuid4().hex, targets=[])
    sessions = []
    for row in transfer["targets"]:
        key = _APP_PREFIX + uuid.uuid4().hex
        sessions.append(Session(key, row["name"], row["folders"], row["host"], row["user"], row["port"], "app"))
        item["targets"].append({"key": key, "label": row["name"], "user": row["user"], "checks": row["checks"],
                                "endpoint": {"host": row["host"], "port": row["port"]}})
    library["items"].append(item)
    return validate_library(library), item, sessions
