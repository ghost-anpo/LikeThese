from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
from migrate_to_windows import CACHES, DATABASES, migrate, table_counts


class MigrateToWindowsTests(unittest.TestCase):
    def test_migration_rewrites_paths_without_changing_source_or_other_data(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, destination, runtime = (root / name for name in ("source", "data", "runtime"))
            source.mkdir()
            runtime.mkdir()
            for name in CACHES:
                (source / name).mkdir()
            for name in DATABASES:
                with closing(sqlite3.connect(source / name)) as db, db:
                    db.executescript("""
                        CREATE TABLE metadata (id INTEGER PRIMARY KEY, value TEXT);
                        INSERT INTO metadata VALUES (1,'first'),(2,'second');
                    """)
                    if name == "catalog.sqlite3":
                        db.executescript("""
                            CREATE TABLE sources (id INTEGER PRIMARY KEY, linux_root TEXT, label TEXT);
                            INSERT INTO sources VALUES (1, '/mnt/d/Example/Photos', 'Main');
                            CREATE TABLE trash_items (id INTEGER PRIMARY KEY, source_root TEXT,
                                original_path TEXT, trash_path TEXT, trash_root TEXT, state TEXT);
                            INSERT INTO trash_items VALUES (3, '/mnt/d/Example/Photos',
                                '/mnt/d/Example/Photos/a.jpg', '/mnt/e/Trash/a.jpg', '/mnt/e/Trash', 'trashed');
                            CREATE TABLE assets (id INTEGER PRIMARY KEY, relative_path TEXT);
                            INSERT INTO assets VALUES (1,'a.jpg'),(2,'b.jpg');
                        """)

            original_bytes = {name: (source / name).read_bytes() for name in DATABASES}
            with redirect_stdout(StringIO()):
                migrate(source, destination, runtime)
            for name in DATABASES:
                self.assertEqual((source / name).read_bytes(), original_bytes[name])
                with closing(sqlite3.connect(source / name)) as old, closing(sqlite3.connect(destination / name)) as new:
                    self.assertEqual(table_counts(old), table_counts(new))
                    self.assertEqual(old.execute("SELECT * FROM metadata").fetchall(),
                                     new.execute("SELECT * FROM metadata").fetchall())
                    if name == "catalog.sqlite3":
                        self.assertEqual(new.execute("SELECT * FROM sources").fetchall(), [(1, r"D:\Example\Photos", "Main")])
                        self.assertEqual(new.execute("SELECT * FROM trash_items").fetchall(), [
                            (3, r"D:\Example\Photos", r"D:\Example\Photos\a.jpg", r"E:\Trash\a.jpg", r"E:\Trash", "trashed"),
                        ])
                        self.assertEqual(old.execute("SELECT * FROM assets").fetchall(),
                                         new.execute("SELECT * FROM assets").fetchall())


if __name__ == "__main__":
    unittest.main()
