"""Load assumptions.yaml and expose values by dotted path."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ASSUMPTIONS = PROJECT_ROOT / "config" / "assumptions.yaml"
DATA_DIR = PROJECT_ROOT / "data"


class Assumptions:
    """Read-only view of assumptions.yaml.

    `a.v("gates.min_cap_rate")` returns the bare value of entries written as
    `{value: ..., kind: ...}`; `a.raw(path)` returns the full entry.
    """

    def __init__(self, data: dict[str, Any]):
        self._data = data

    @classmethod
    def load(cls, path: Path | str = DEFAULT_ASSUMPTIONS) -> "Assumptions":
        with open(path) as f:
            return cls(yaml.safe_load(f))

    def raw(self, path: str) -> Any:
        node: Any = self._data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(f"assumptions.yaml has no entry '{path}'")
            node = node[part]
        return node

    def v(self, path: str) -> Any:
        node = self.raw(path)
        if isinstance(node, dict) and "value" in node:
            return node["value"]
        return node

    def with_overrides(self, overrides: dict[str, Any]) -> "Assumptions":
        """Return a copy with `{dotted.path: value}` overrides (CLI inputs)."""
        data = copy.deepcopy(self._data)
        for path, value in overrides.items():
            if value is None:
                continue
            parts = path.split(".")
            node = data
            for part in parts[:-1]:
                node = node[part]
            leaf = node.get(parts[-1])
            if isinstance(leaf, dict) and "value" in leaf:
                leaf["value"] = value
                leaf["kind"] = "criterion"
                leaf["note"] = "set by CLI input for this run"
            else:
                node[parts[-1]] = value
        return Assumptions(data)

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def flatten(self) -> list[dict[str, Any]]:
        """Every leaf setting with its kind and source, for the audit workbook."""
        rows: list[dict[str, Any]] = []

        def walk(prefix: str, node: Any) -> None:
            if isinstance(node, dict) and "value" in node:
                rows.append(
                    {
                        "setting": prefix,
                        "value": node["value"],
                        "kind": node.get("kind", ""),
                        "source": node.get("source", ""),
                        "date": node.get("date", ""),
                        "note": node.get("note", ""),
                    }
                )
            elif isinstance(node, dict):
                for k, child in node.items():
                    walk(f"{prefix}.{k}" if prefix else str(k), child)
            else:
                rows.append({"setting": prefix, "value": node, "kind": "", "source": "", "date": "", "note": ""})

        walk("", self._data)
        return rows
