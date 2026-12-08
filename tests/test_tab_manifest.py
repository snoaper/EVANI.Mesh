"""The tab's two manifests: Evani.App refuses a tab whose description is over 300 characters (tab 0.5.6 was
refused at 311), and the two files must agree."""
import json
from pathlib import Path

TAB = Path(__file__).resolve().parent.parent / "tab"
MAX_DESCRIPTION = 300
FILES = ("tab.json", "manifest.json")


def _load(name):
    return json.loads((TAB / name).read_text(encoding="utf-8"))


def test_description_fits_evani_app_limit():
    for name in FILES:
        text = _load(name)["description"]
        assert len(text) <= MAX_DESCRIPTION, f"{name}: description is {len(text)} characters, Evani.App allows {MAX_DESCRIPTION}"


def test_both_manifests_say_the_same():
    a, b = _load("tab.json"), _load("manifest.json")
    for key in ("version", "description"):
        assert a[key] == b[key], f"tab.json and manifest.json differ in {key}"
