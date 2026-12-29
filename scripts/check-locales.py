"""Verify i18n namespaces, nested messages and placeholder names."""
import json
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "frontend/src/i18n/locales"


def catalog(locale):
    result = {}

    def visit(path, value):
        if isinstance(value, dict):
            for key, child in value.items():
                visit(f"{path}.{key}", child)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                visit(f"{path}[{i}]", child)
        else:
            result[path] = sorted(set(re.findall(r"{{\s*([\w.]+)", str(value))))

    for file in (root / locale).glob("*.json"):
        visit(file.stem, json.loads(file.read_text(encoding="utf-8-sig")))
    if not result:
        raise SystemExit(f"No messages for {locale}")
    return result


base = catalog("en")
for language in ("fa", "fr"):
    other = catalog(language)
    errors = sorted(k for k in base.keys() | other.keys() if base.get(k) != other.get(k))
    if errors:
        raise SystemExit(f"{language} missing or mismatched messages: {errors}")
print(f"Verified {len(base)} messages across en, fa and fr")
