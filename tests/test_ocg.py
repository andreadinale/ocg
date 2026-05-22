from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ocg.config import SCHEMA_VERSION, database_path, discover_project_root
import ocg.db as db_module
from ocg.db import open_database
from ocg.indexer import sync_project
from ocg.query import compute_impact, fetch_callers, fetch_callees, resolve_symbol


class CodeGraphTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        (self.root / ".git").mkdir()
        self.write(
            "service.py",
            """
class Formatter:
    def render(self, name: str) -> str:
        return name.upper()


def build_formatter() -> Formatter:
    return Formatter()


def run(name: str) -> str:
    formatter = build_formatter()
    return formatter.render(name)
""",
        )
        self.write(
            "app.py",
            """
from service import run


def main(name: str) -> str:
    return run(name)
""",
        )
        self.connection = open_database(self.root)

    def tearDown(self) -> None:
        self.connection.close()
        self.tempdir.cleanup()

    def test_sync_and_queries(self) -> None:
        report = sync_project(self.connection, self.root)
        self.assertEqual(report.indexed, 2)

        run_symbol = resolve_symbol(self.connection, "service.run")
        callers = fetch_callers(self.connection, run_symbol.key)
        caller_pairs = {(row["source_full_name"], row["kind"]) for row in callers}
        self.assertIn(("app", "IMPORTS"), caller_pairs)
        self.assertIn(("app.main", "CALLS"), caller_pairs)

        callees = fetch_callees(self.connection, run_symbol.key)
        callee_names = {row["target_full_name"] or row["target_display"] for row in callees}
        self.assertIn("service.build_formatter", callee_names)
        self.assertIn("service.Formatter.render", callee_names)

        impact = compute_impact(self.connection, run_symbol.key)
        impact_names = [item[1].full_name for item in impact]
        self.assertIn("app", impact_names)
        self.assertIn("app.main", impact_names)

    def test_invalid_existing_file_drops_stale_symbols(self) -> None:
        first_report = sync_project(self.connection, self.root)
        self.assertEqual(first_report.indexed, 2)

        self.write(
            "service.py",
            """
def broken(
""",
        )

        second_report = sync_project(self.connection, self.root)
        self.assertTrue(second_report.full_reindex)
        self.assertTrue(second_report.warnings)

        with self.assertRaises(LookupError):
            resolve_symbol(self.connection, "service.run")

        app_symbol = resolve_symbol(self.connection, "app.main")
        callees = fetch_callees(self.connection, app_symbol.key)
        self.assertEqual(len(callees), 1)
        self.assertIsNone(callees[0]["target_full_name"])
        self.assertEqual(callees[0]["target_display"], "run")

    def test_mtime_only_change_updates_file_metadata(self) -> None:
        first_report = sync_project(self.connection, self.root)
        self.assertEqual(first_report.indexed, 2)

        before_row = self.connection.execute(
            "SELECT mtime_ns FROM files WHERE path = ?",
            ("service.py",),
        ).fetchone()
        self.assertIsNotNone(before_row)

        service_path = self.root / "service.py"
        old_mtime_ns = service_path.stat().st_mtime_ns
        new_mtime_ns = old_mtime_ns + 5_000_000_000
        os.utime(service_path, ns=(new_mtime_ns, new_mtime_ns))

        second_report = sync_project(self.connection, self.root)
        self.assertEqual(second_report.indexed, 0)
        self.assertEqual(second_report.changed, 0)

        after_row = self.connection.execute(
            "SELECT mtime_ns FROM files WHERE path = ?",
            ("service.py",),
        ).fetchone()
        self.assertIsNotNone(after_row)
        self.assertEqual(after_row["mtime_ns"], new_mtime_ns)

    def test_annotation_uses_cover_common_generics(self) -> None:
        self.write(
            "typesample.py",
            """
class Foo:
    pass


def wrap(items: list[Foo], fallback: Foo | None, options: dict[str, Foo]) -> tuple[Foo, list[Foo]]:
    return fallback or items[0], items
""",
        )

        sync_project(self.connection, self.root)
        foo_symbol = resolve_symbol(self.connection, "typesample.Foo")
        callers = fetch_callers(self.connection, foo_symbol.key)
        wrap_uses = [
            row
            for row in callers
            if row["source_full_name"] == "typesample.wrap" and row["kind"] == "USES"
        ]
        self.assertGreaterEqual(len(wrap_uses), 4)

    def test_comprehension_target_shadows_outer_symbol(self) -> None:
        self.write(
            "compcase.py",
            """
def factory() -> object:
    return object()


def call_each(factories):
    return [factory() for factory in factories]
""",
        )

        sync_project(self.connection, self.root)
        call_each_symbol = resolve_symbol(self.connection, "compcase.call_each")
        callees = fetch_callees(self.connection, call_each_symbol.key)
        exact_names = {row["target_full_name"] for row in callees if row["target_full_name"]}
        unknown_names = {
            row["target_display"]
            for row in callees
            if row["target_full_name"] is None
        }
        self.assertNotIn("compcase.factory", exact_names)
        self.assertIn("factory", unknown_names)

    def test_schema_version_mismatch_rebuilds_cache(self) -> None:
        sync_project(self.connection, self.root)
        self.connection.close()

        raw = sqlite3.connect(database_path(self.root))
        raw.execute(
            "UPDATE meta SET value = ? WHERE key = 'schema_version'",
            ("0",),
        )
        raw.commit()
        raw.close()

        self.connection = open_database(self.root)
        version_row = self.connection.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        files_row = self.connection.execute(
            "SELECT COUNT(*) AS total FROM files"
        ).fetchone()
        self.assertEqual(version_row["value"], str(SCHEMA_VERSION))
        self.assertEqual(files_row["total"], 0)

    def test_project_root_is_cwd(self) -> None:
        nested = self.root / "pkg" / "subdir"
        nested.mkdir(parents=True)
        self.assertEqual(discover_project_root(nested), nested)

    def test_php_sync_and_queries(self) -> None:
        self.write(
            "src/Service/Formatter.php",
            """
<?php

namespace App\\Service;

class Formatter {
    public function render(string $name): string {
        return strtoupper($name);
    }
}

function build_formatter(): Formatter {
    return new Formatter();
}

function run(string $name): string {
    $formatter = build_formatter();
    return $formatter->render($name);
}
""",
        )
        self.write(
            "src/App/HomeController.php",
            """
<?php

namespace App\\App;

use App\\Service\\Formatter;
use function App\\Service\\build_formatter;
use function App\\Service\\run as run_formatter;

class HomeController extends Formatter {
    public function index(string $name): string {
        $local = build_formatter();
        $this->render($name);
        return run_formatter($name) . $local->render($name);
    }
}
""",
        )

        report = sync_project(self.connection, self.root)
        self.assertEqual(report.indexed, 4)

        run_symbol = resolve_symbol(self.connection, "App\\Service\\run")
        callers = fetch_callers(self.connection, run_symbol.key)
        caller_pairs = {(row["source_full_name"], row["kind"]) for row in callers}
        self.assertIn(("src.App.HomeController", "IMPORTS"), caller_pairs)
        self.assertIn(("App\\App\\HomeController.index", "CALLS"), caller_pairs)

        method_symbol = resolve_symbol(self.connection, "App\\App\\HomeController.index")
        callees = fetch_callees(self.connection, method_symbol.key)
        callee_names = {row["target_full_name"] or row["target_display"] for row in callees}
        self.assertIn("App\\Service\\build_formatter", callee_names)
        self.assertIn("App\\Service\\Formatter.render", callee_names)

        formatter_symbol = resolve_symbol(self.connection, "App\\Service\\Formatter")
        formatter_callers = fetch_callers(self.connection, formatter_symbol.key)
        formatter_pairs = {(row["source_full_name"], row["kind"]) for row in formatter_callers}
        self.assertIn(("App\\Service\\build_formatter", "CALLS"), formatter_pairs)
        self.assertIn(("src.App.HomeController", "IMPORTS"), formatter_pairs)
        self.assertIn(("App\\App\\HomeController", "INHERITS"), formatter_pairs)

        impact = compute_impact(self.connection, formatter_symbol.key)
        impact_names = [item[1].full_name for item in impact]
        self.assertIn("App\\App\\HomeController", impact_names)

    def test_php_grouped_use_imports(self) -> None:
        self.write(
            "src/Support/Types.php",
            """
<?php

namespace App\\Support;

class Input {}
class Output {}
""",
        )
        self.write(
            "src/Worker/Job.php",
            """
<?php

namespace App\\Worker;

use App\\Support\\{Input, Output as FinalOutput};

function handle(Input $input): FinalOutput {
    return new FinalOutput();
}
""",
        )

        sync_project(self.connection, self.root)

        input_symbol = resolve_symbol(self.connection, "App\\Support\\Input")
        input_callers = {(row["source_full_name"], row["kind"]) for row in fetch_callers(self.connection, input_symbol.key)}
        self.assertIn(("src.Worker.Job", "IMPORTS"), input_callers)
        self.assertIn(("App\\Worker\\handle", "USES"), input_callers)

        output_symbol = resolve_symbol(self.connection, "App\\Support\\Output")
        output_callers = {(row["source_full_name"], row["kind"]) for row in fetch_callers(self.connection, output_symbol.key)}
        self.assertIn(("src.Worker.Job", "IMPORTS"), output_callers)
        self.assertIn(("App\\Worker\\handle", "USES"), output_callers)

    def test_vendor_directory_is_ignored(self) -> None:
        self.write(
            "vendor/package/Hidden.php",
            """
<?php

namespace Vendor\\Package;

function hidden(): void {}
""",
        )

        report = sync_project(self.connection, self.root)
        self.assertEqual(report.scanned, 2)
        with self.assertRaises(LookupError):
            resolve_symbol(self.connection, "Vendor\\Package\\hidden")

    def test_php_duplicate_conditional_functions_do_not_crash_indexing(self) -> None:
        self.write(
            "compat.php",
            """
<?php

if (!function_exists('utf8_encode')) {
    if (extension_loaded('mbstring')) {
        function utf8_encode($text): string {
            return $text;
        }
    } else {
        function utf8_encode($text): string {
            return $text;
        }
    }
}
""",
        )

        report = sync_project(self.connection, self.root)
        self.assertEqual(report.indexed, 3)
        symbol = resolve_symbol(self.connection, "utf8_encode")
        self.assertEqual(symbol.full_name, "utf8_encode")

    def test_locked_schema_reset_reports_human_error(self) -> None:
        sync_project(self.connection, self.root)
        self.connection.close()

        raw = sqlite3.connect(database_path(self.root))
        raw.execute(
            "UPDATE meta SET value = ? WHERE key = 'schema_version'",
            ("0",),
        )
        raw.commit()

        lock = sqlite3.connect(database_path(self.root))
        lock.execute("BEGIN EXCLUSIVE")
        try:
            with mock.patch.object(db_module, "DB_TIMEOUT_SECONDS", 0.01):
                with self.assertRaises(sqlite3.OperationalError) as error:
                    open_database(self.root)
            self.assertIn("database is locked", str(error.exception))
            self.assertIn("close other ocg/OpenCode sessions", str(error.exception))
        finally:
            lock.rollback()
            lock.close()
            raw.close()
            self.connection = open_database(self.root)

    def write(self, relative_path: str, source: str) -> None:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
