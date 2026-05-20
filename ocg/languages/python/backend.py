"""Python backend — thin orchestrator.

Delegates declaration extraction to declare.py and edge resolution to collect.py.
The backend itself is just the glue that the registry discovers.
"""

from __future__ import annotations

from pathlib import Path

from ocg.languages.base import LanguageBackend
from ocg.model import EdgeRecord, FileRecord, ParsedFile, ProjectIndex, ScannedFile

from .collect import RelationCollector
from .declare import DeclarationCollector, build_api_hash
from .keys import module_name_from_path


class PythonBackend(LanguageBackend):
    name = "python"

    def matches_path(self, relative_path: str) -> bool:
        return relative_path.endswith(".py")

    def parse(self, project_root: Path, scanned_file: ScannedFile, source: str, content_hash: str) -> ParsedFile:
        import ast

        tree = ast.parse(source, filename=scanned_file.path, type_comments=True)
        module = module_name_from_path(scanned_file.path)
        collector = DeclarationCollector(module)
        collector.collect(tree)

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
            tree=tree,
            symbols=collector.symbols,
            parameters=collector.parameters,
            returns=collector.returns,
        )

    def collect_edges(self, parsed_file: ParsedFile, project_index: ProjectIndex) -> list[EdgeRecord]:
        collector = RelationCollector(parsed_file, project_index)
        return collector.collect()
