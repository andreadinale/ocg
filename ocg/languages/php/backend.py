"""PHP backend.

Like the Python backend, this file is only glue. The scanner stays simple on
purpose: fast declarations first, best-effort edges second, no magic.
"""

from __future__ import annotations

from pathlib import Path

from ocg.languages.base import LanguageBackend
from ocg.model import EdgeRecord, FileRecord, ParsedFile, ProjectIndex, ScannedFile

from .collect import RelationCollector
from .declare import DeclarationCollector, build_api_hash
from .keys import module_name_from_path


class PHPBackend(LanguageBackend):
    name = "php"

    def matches_path(self, relative_path: str) -> bool:
        return relative_path.endswith(".php")

    def parse(self, project_root: Path, scanned_file: ScannedFile, source: str, content_hash: str) -> ParsedFile:
        module = module_name_from_path(scanned_file.path)
        collector = DeclarationCollector(module)
        collector.collect(source)

        file_record = FileRecord(
            path=scanned_file.path,
            module=module,
            language=self.name,
            mtime_ns=scanned_file.mtime_ns,
            size=scanned_file.size,
            content_hash=content_hash,
            api_hash=build_api_hash(collector.symbols, collector.parameters, collector.returns),
        )
        return ParsedFile(
            file=file_record,
            source=source,
            tree=None,
            symbols=collector.symbols,
            parameters=collector.parameters,
            returns=collector.returns,
        )

    def collect_edges(self, parsed_file: ParsedFile, project_index: ProjectIndex) -> list[EdgeRecord]:
        return RelationCollector(parsed_file, project_index).collect()
