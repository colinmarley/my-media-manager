"""
.env.example and backend/.env.example document every backend setting.

Each field of config/settings.py must appear in both files under one of the
environment names it is read from (its alias, or MEDIA_LIBRARY_<NAME>), on a
line, commented out or not, right below a one-line comment that gives its
default. Adding a setting without documenting it fails here.
"""

import ipaddress
import re
from pathlib import Path

import pytest

from config.settings import LibrarySettings

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = [REPO / ".env.example", REPO / "backend" / ".env.example"]
ASSIGNMENT = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=")


def _env_names(field_name, field) -> set[str]:
    names = {f"MEDIA_LIBRARY_{field_name.upper()}"}
    alias = field.validation_alias
    if alias is not None:
        names.update(getattr(alias, "choices", None) or [alias])
    return {str(name).upper() for name in names}


def _documented(path: Path) -> set[str]:
    """Names assigned right below a comment line that states a default."""
    lines = path.read_text(encoding="utf-8").splitlines()
    found = set()
    for index, line in enumerate(lines):
        match = ASSIGNMENT.match(line.strip())
        if not match or index == 0:
            continue
        previous = lines[index - 1].strip()
        if previous.startswith("#") and not ASSIGNMENT.match(previous) and "Default" in previous:
            found.add(match.group(1))
    return found


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: str(p.relative_to(REPO)))
def test_every_setting_is_documented(path):
    documented = _documented(path)
    missing = sorted(
        name for name, field in LibrarySettings.model_fields.items()
        if not (_env_names(name, field) & documented)
    )
    assert missing == [], (
        f"{path.name}: add a commented line with a 'Default:' comment above it for: {', '.join(missing)}"
    )


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: str(p.relative_to(REPO)))
def test_examples_hold_no_private_addresses(path):
    text = path.read_text(encoding="utf-8")
    for candidate in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        assert address.is_loopback or not address.is_private, f"{path.name} names a LAN address: {candidate}"
