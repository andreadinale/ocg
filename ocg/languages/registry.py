"""Explicit backend registry.

Keeping registration in one small file makes later language additions easy to
audit: add a new folder, import the backend here, and append it to the list.
"""

from __future__ import annotations

from .base import LanguageBackend
from .php import PHPBackend
from .python import PythonBackend


class BackendRegistry:
    def __init__(self) -> None:
        self.backends: list[LanguageBackend] = [PythonBackend(), PHPBackend()]

    def backend_for_path(self, relative_path: str) -> LanguageBackend | None:
        for backend in self.backends:
            if backend.matches_path(relative_path):
                return backend
        return None


def build_registry() -> BackendRegistry:
    return BackendRegistry()
