"""Local HACS and Hassfest compliance validation tests."""

from __future__ import annotations

import json
from pathlib import Path
import re
import struct
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENT_DIR = REPO_ROOT / "custom_components" / "zagonel_smartbanho"

VALID_IOT_CLASSES = {
    "assumed_state",
    "calculated",
    "cloud_polling",
    "cloud_push",
    "local_polling",
    "local_push",
}
VALID_INTEGRATION_TYPES = {
    "device",
    "entity",
    "hardware",
    "helper",
    "hub",
    "service",
    "system",
    "virtual",
}
VALID_HACS_KEYS = {
    "name",
    "content_in_root",
    "zip_release",
    "filename",
    "hide_default_branch",
    "country",
    "homeassistant",
    "hacs",
}


def _collect_keys_and_placeholders(
    data: dict[str, Any], prefix: str = ""
) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_collect_keys_and_placeholders(value, path))
        elif isinstance(value, str):
            # Hassfest forbids single-quoted placeholders like '{foo}'.
            assert not re.search(r"'\{\w+\}'", value), (
                f"Single-quoted placeholder at {path}: {value!r}"
            )
            out[path] = set(re.findall(r"\{(\w+)\}", value))
    return out


def test_manifest_hassfest_compliance() -> None:
    manifest_path = COMPONENT_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    keys = list(manifest.keys())

    # Hassfest requires domain and name first, followed by remaining keys in alphabetical order.
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])
    assert manifest["domain"] == COMPONENT_DIR.name
    assert manifest["iot_class"] in VALID_IOT_CLASSES
    assert manifest["integration_type"] in VALID_INTEGRATION_TYPES
    assert manifest["config_flow"] is True
    assert manifest["documentation"].startswith("https://")
    assert manifest["issue_tracker"].startswith("https://")
    assert re.match(r"^\d+\.\d+\.\d+$", manifest["version"])
    assert all(owner.startswith("@") for owner in manifest["codeowners"])


def test_hacs_json_v2_compliance() -> None:
    hacs_path = REPO_ROOT / "hacs.json"
    hacs = json.loads(hacs_path.read_text(encoding="utf-8"))
    assert "name" in hacs
    # Deprecated/removed keys in HACS 2.0 (such as render_readme) must not be present.
    assert set(hacs.keys()).issubset(VALID_HACS_KEYS)
    assert not (REPO_ROOT / "info.md").exists()
    assert (REPO_ROOT / "README.md").exists()


def test_translations_and_services_parity() -> None:
    strings = json.loads((COMPONENT_DIR / "strings.json").read_text(encoding="utf-8"))
    en = json.loads(
        (COMPONENT_DIR / "translations" / "en.json").read_text(encoding="utf-8")
    )
    pt_br = json.loads(
        (COMPONENT_DIR / "translations" / "pt-BR.json").read_text(encoding="utf-8")
    )

    assert strings == en

    en_map = _collect_keys_and_placeholders(en)
    pt_map = _collect_keys_and_placeholders(pt_br)
    assert set(en_map.keys()) == set(pt_map.keys())
    for key in en_map:
        assert en_map[key] == pt_map[key], f"Placeholder mismatch at {key}"

    services = yaml.safe_load(
        (COMPONENT_DIR / "services.yaml").read_text(encoding="utf-8")
    )
    assert set(services.keys()) == set(strings["services"].keys())
    for svc_name, svc_cfg in services.items():
        yaml_fields = set((svc_cfg or {}).get("fields", {}).keys())
        str_fields = set(strings["services"][svc_name].get("fields", {}).keys())
        assert yaml_fields == str_fields


def test_icons_json_matches_entities_and_services() -> None:
    icons = json.loads((COMPONENT_DIR / "icons.json").read_text(encoding="utf-8"))
    strings = json.loads((COMPONENT_DIR / "strings.json").read_text(encoding="utf-8"))

    assert set(icons["entity"].keys()) == set(strings["entity"].keys())
    for platform, entities in strings["entity"].items():
        assert set(icons["entity"][platform].keys()) == set(entities.keys())
        for entry in icons["entity"][platform].values():
            assert entry["default"].startswith("mdi:")
            for state_icon in entry.get("state", {}).values():
                assert state_icon.startswith("mdi:")

    assert set(icons["services"].keys()) == set(strings["services"].keys())
    for entry in icons["services"].values():
        assert entry["service"].startswith("mdi:")


def test_brand_assets_present_and_valid_png() -> None:
    brand_dir = COMPONENT_DIR / "brand"
    expected = {
        "icon.png": (256, 256),
        "icon@2x.png": (512, 512),
        "dark_icon.png": (256, 256),
        "dark_icon@2x.png": (512, 512),
        "logo.png": (512, 256),
        "logo@2x.png": (1024, 512),
        "dark_logo.png": (512, 256),
        "dark_logo@2x.png": (1024, 512),
    }
    for filename, dims in expected.items():
        path = brand_dir / filename
        assert path.exists(), f"Missing brand asset: {filename}"
        header = path.read_bytes()[:24]
        assert header[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", header[16:24]) == dims
