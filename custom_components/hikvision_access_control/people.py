"""Merge device users by their employee number."""
from __future__ import annotations

from typing import Any


def merge_people(per_device: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Treat the employee number as the shared identity across devices."""
    groups: dict[str, dict[str, Any]] = {}
    for eid, users in per_device.items():
        for u in users:
            employee_no = str(u["employee_no"])
            group = groups.setdefault(employee_no, {
                "employee_no": employee_no, "name": u["name"], "entries": {},
            })
            if eid in group["entries"]:
                raise ValueError(f"duplicate employee number on device {eid}")
            group["entries"][eid] = u
    people = []
    for i, g in enumerate(sorted(groups.values(), key=lambda g: g["name"].lower())):
        cards = sorted({c for u in g["entries"].values() for c in u.get("cards") or []})
        people.append({"id": i, **g, "cards": cards})
    return people


def find_by_card(per_device: dict[str, list[dict[str, Any]]], card_no: str) -> dict[str, Any] | None:
    for p in merge_people(per_device):
        if card_no in p["cards"]:
            return p
    return None
