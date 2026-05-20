"""Shared language backend contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ocg.model import EdgeRecord, ParsedFile, ProjectIndex, ScannedFile


class LanguageBackend(ABC):
    name: str

    @abstractmethod
    def matches_path(self, relative_path: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def parse(self, project_root: Path, scanned_file: ScannedFile, source: str, content_hash: str) -> ParsedFile:
        raise NotImplementedError

    @abstractmethod
    def collect_edges(self, parsed_file: ParsedFile, project_index: ProjectIndex) -> list[EdgeRecord]:
        raise NotImplementedError
