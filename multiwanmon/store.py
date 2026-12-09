"""Configuration kept in <data>/config.json: load, validate, save."""

import copy
import ipaddress
import zoneinfo
import json
import os
import re
import threading
from pathlib import Path

from .backend import DEFAULT_TIMINGS

SECURITY = ("starttls", "ssl", "none")
MAIL_LANGS = ("en", "pt-BR")
MAX_LABEL = 32
MAX_PREFIX = 30
NUMBERS = ("interval", "retry_interval", "down_after", "up_after", "ping_timeout")
_ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+$")
_SEPARATORS = re.compile(r"[\s,;]+")

DEFAULT_EMAIL = {
    "enabled": False,      # off keeps every other value, ready to be switched on again
    "smtp_host": "",
    "smtp_port": 587,
    "security": "starttls",
    "username": "",
    "password": "",
    "from": "",
    "to": [],
    "subject_prefix": "[WAN]",
    "language": "en",
}


def default_config() -> dict:
    return {
        "version": 1,
        "auth": None,
        "network": None,
        "wans": [],
        "email": copy.deepcopy(DEFAULT_EMAIL),
        "timings": copy.deepcopy(DEFAULT_TIMINGS),
        "timezone": None,      # IANA name; None until chosen, meaning the host's time zone
    }


class Store:
    def __init__(self, data_dir: str) -> None:
        self.path = Path(data_dir) / "config.json"
        self._lock = threading.RLock()
        self._stamp = self._on_disk()
        self._config = self._load()

    def _on_disk(self):
        """Identifies the file's current contents, or None when there is no file."""
        try:
            info = self.path.stat()
            return (info.st_mtime_ns, info.st_ino, info.st_size)
        except FileNotFoundError:
            return None

    def _load(self) -> dict:
        config = default_config()
        try:
            config.update(json.loads(self.path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        config["email"] = {**DEFAULT_EMAIL, **config["email"]}
        for old in ("setup", "enabled"):        # left by versions that had a setup wizard
            config.pop(old, None)
        return config

    def _refresh(self) -> None:
        """Pick up a change made by another process (the reset commands) without a restart."""
        stamp = self._on_disk()
        if stamp != self._stamp:
            self._stamp = stamp
            self._config = self._load()

    def get(self) -> dict:
        with self._lock:
            self._refresh()
            return copy.deepcopy(self._config)

    def update(self, change) -> dict:
        """Apply change(config) to a copy and save it; nothing changes if either step fails."""
        with self._lock:
            self._refresh()
            config = copy.deepcopy(self._config)
            change(config)
            self._save(config)
            self._config = config
            return copy.deepcopy(config)

    def reset(self) -> None:
        self.erase()

    def _save(self, config: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
        self._stamp = self._on_disk()

    def erase(self) -> None:
        """Remove every setting, including the password."""
        with self._lock:
            self.path.unlink(missing_ok=True)
            self._refresh()


# --- validation ------------------------------------------------------------------
# Each check returns (clean value, errors); errors maps a form field to an i18n key.

def _ipv4(text: str):
    try:
        return ipaddress.IPv4Address(text.strip())
    except ValueError:
        return None


def split_list(text: str) -> list[str]:
    return [item for item in _SEPARATORS.split(text.strip()) if item]


def check_password(password: str, again: str) -> dict:
    if not password:        # any password will do: its strength is the user's own business
        return {"password": "err.password.empty"}
    if password != again:
        return {"password2": "err.password.mismatch"}
    return {}


def check_network(parent: str, interfaces: list, wans: list):
    iface = next((i for i in interfaces if i["name"] == parent), None)
    if iface is None:
        return None, {"parent": "err.network.parent"}
    subnet = ipaddress.IPv4Network(iface["subnet"])
    if any(_ipv4(wan["source_ip"]) not in subnet for wan in wans):
        return None, {"parent": "err.network.wans_outside"}
    return {"parent": iface["name"], "subnet": iface["subnet"],
            "gateway": iface["gateway"], "address": iface.get("address")}, {}


def check_wan(label: str, ip_text: str, config: dict, skip: int | None = None):
    """skip is the position of the WAN being edited, which may keep its own name and address."""
    others = [wan for index, wan in enumerate(config["wans"]) if index != skip]
    errors = {}
    label = " ".join(label.split())
    if not label:
        errors["label"] = "err.label.empty"
    elif len(label) > MAX_LABEL:
        errors["label"] = "err.label.long"
    elif any(wan["label"].casefold() == label.casefold() for wan in others):
        errors["label"] = "err.label.duplicate"

    network = config["network"]
    ip = _ipv4(ip_text)
    if ip is None:
        errors["source_ip"] = "err.ip.invalid"
    else:
        subnet = ipaddress.IPv4Network(network["subnet"])
        if ip not in subnet or ip in (subnet.network_address, subnet.broadcast_address):
            errors["source_ip"] = "err.ip.outside"
        elif str(ip) == network["gateway"]:
            errors["source_ip"] = "err.ip.gateway"
        elif str(ip) == network.get("address"):
            errors["source_ip"] = "err.ip.host"
        elif any(wan["source_ip"] == str(ip) for wan in others):
            errors["source_ip"] = "err.ip.duplicate"
    if errors:
        return None, errors
    return {"label": label, "source_ip": str(ip)}, {}


def check_timezone(name: str):
    name = name.strip()
    try:
        zoneinfo.ZoneInfo(name)
    except (KeyError, ValueError, OSError):     # unknown name, or not a name at all
        return None, {"timezone": "err.timezone"}
    return name, {}


def check_timings(form: dict):
    errors = {}
    timings = {}
    for name in NUMBERS:
        try:
            timings[name] = int(form.get(name, "").strip())
        except ValueError:
            errors[name] = "err.number"
    for name in ("interval", "retry_interval", "ping_timeout"):
        if name in timings and timings[name] <= 0:
            errors[name] = "err.positive"
    for name in ("down_after", "up_after"):
        if name in timings and timings[name] < 0:
            errors[name] = "err.not_negative"
    if not errors:
        if timings["retry_interval"] > timings["interval"]:
            errors["retry_interval"] = "err.timings.retry"
        elif timings["ping_timeout"] >= timings["retry_interval"]:
            errors["ping_timeout"] = "err.timings.timeout"
    return (None, errors) if errors else (timings, {})


def check_targets(text: str):
    """The addresses every WAN is tested against."""
    targets = split_list(text)
    if not targets:
        return None, {"targets": "err.targets.empty"}
    if any(_ipv4(target) is None for target in targets):
        return None, {"targets": "err.targets.invalid"}
    return [str(_ipv4(target)) for target in targets], {}


def check_email(form: dict, current: dict):
    """The SMTP password is write-only: an empty field keeps the stored one."""
    errors = {}
    email = {
        "enabled": True,
        "smtp_host": form.get("smtp_host", "").strip(),
        "security": form.get("security", ""),
        "username": form.get("username", "").strip(),
        "password": form.get("smtp_password", "") or current.get("password", ""),
        "from": form.get("from", "").strip(),
        "to": split_list(form.get("to", "")),
        "subject_prefix": form.get("subject_prefix", "").strip(),
        "language": form.get("language", ""),
    }
    if not email["smtp_host"]:
        errors["smtp_host"] = "err.required"
    try:
        email["smtp_port"] = int(form.get("smtp_port", "").strip())
        if not 1 <= email["smtp_port"] <= 65535:
            raise ValueError
    except ValueError:
        errors["smtp_port"] = "err.port"
    if email["security"] not in SECURITY:
        errors["security"] = "err.choice"
    if email["language"] not in MAIL_LANGS:
        errors["language"] = "err.choice"
    if email["from"]:
        if not _ADDRESS.match(email["from"]):
            errors["from"] = "err.address"
    elif not _ADDRESS.match(email["username"]):
        errors["from"] = "err.from.missing"
    if not email["to"]:
        errors["to"] = "err.to.empty"
    elif not all(_ADDRESS.match(address) for address in email["to"]):
        errors["to"] = "err.address"
    if len(email["subject_prefix"]) > MAX_PREFIX:
        errors["subject_prefix"] = "err.prefix.long"
    return (None, errors) if errors else (email, {})
