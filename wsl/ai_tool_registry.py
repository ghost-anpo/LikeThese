"""Declared image and catalog tools used by the review service.

Image tools implement the pixel workflow. Catalog workers supply their own
read-only plan and command and can declare task form options. Keep model loading
inside worker callbacks so registration and preflight stay lightweight.
"""

from dataclasses import dataclass
from importlib import import_module
from typing import Callable


@dataclass(frozen=True)
class ToolSpec:
    id: str
    group: str
    label: str
    note: str
    default_classification: str
    allow_full: bool
    module: str
    analyze: Callable
    setup: Callable
    save: Callable
    pending: Callable
    preflight: Callable
    detail: Callable
    max_side: int | None
    command: Callable | None = None
    prepare: Callable | None = None


@dataclass(frozen=True)
class CatalogToolSpec:
    id: str
    group: str
    label: str
    note: str
    allow_full: bool
    manifest_paths: bool
    command: Callable
    plan: Callable


def _specs():
    yield import_module("color_spectrum").tool_spec(ToolSpec)
    yield import_module("florence_tagger").tool_spec(ToolSpec)
    yield from import_module("apple_metadata_importer").tool_spec(CatalogToolSpec)


TOOLS = {spec.id: spec for spec in _specs()}
