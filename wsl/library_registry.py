"""Catalog-backed library registration and normalized local directory paths."""

from contextlib import closing
import os
from pathlib import Path, PureWindowsPath
import re
from uuid import uuid4

import catalog
from clipstral_index import VIDEO_EXTENSIONS


def local_path(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("请输入本地绝对目录")
    value = value.strip()
    if re.match(r"^[a-zA-Z]:[\\/]", value):
        windows = PureWindowsPath(value)
        path = Path("/mnt", windows.drive[0].lower(), *windows.parts[1:])
    else:
        unc = re.fullmatch(r"\\\\(?:wsl\.localhost|wsl\$)\\[^\\]+\\(.*)", value, re.I)
        path = Path("/", *unc[1].split("\\")) if unc else Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("请输入本地绝对目录")
    return path.resolve()


def windows_path(path, distribution):
    match = re.fullmatch(r"/mnt/([a-z])(?:/(.*))?", str(path))
    if match:
        return match[1].upper() + ":\\" + (match[2] or "").replace("/", "\\")
    return "\\\\wsl.localhost\\" + distribution + str(path).replace("/", "\\")


def _path_key(path):
    value = str(path)
    return value.casefold() if re.match(r"^/mnt/[a-z](?:/|$)", value) else value


def overlaps(left, right):
    left, right = Path(_path_key(left)), Path(_path_key(right))
    return left.is_relative_to(right) or right.is_relative_to(left)


def paths_below(scope):
    """Inclusive lower and exclusive upper bound for a literal directory prefix."""
    return scope + "/", scope + "0"


_SIDECAR_SUFFIXES = ("-metadata", ".ocr")


def visible_directory(name):
    return (not name.startswith(".") and name.casefold() != "@eadir"
            and not name.casefold().endswith(_SIDECAR_SUFFIXES))


def subdirectories(root):
    try:
        with os.scandir(root) as entries:
            return sorted(entry.name for entry in entries
                          if visible_directory(entry.name) and entry.is_dir(follow_symlinks=False))
    except OSError:
        return []


def scope_parts(scope):
    if not isinstance(scope, str) or "\0" in scope or "\\" in scope:
        raise ValueError("图库目录必须使用规范的相对路径")
    parts = scope.split("/") if scope else ()
    if any(not part or not visible_directory(part) for part in parts):
        raise ValueError("图库目录必须使用规范的相对路径，且不能指向旁支目录")
    return parts


def resolve_directory(root, scope="", *, allow_offline_root=False):
    """Resolve each requested component without enumerating siblings."""
    root = Path(root)
    parts = scope_parts(scope)
    try:
        same_root = not root.is_symlink() and root.resolve() == root
    except RuntimeError as error:
        raise ValueError("图库根路径包含无法解析的符号链接") from error
    if not same_root:
        raise ValueError("图库根路径已改变，请重新绑定")
    if not root.is_dir():
        if not parts and allow_offline_root:
            return root
        raise ValueError("图库目录离线")
    directory = root
    for part in parts:
        directory /= part
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("图库子目录不存在或已移除")
    return directory


class LibraryRegistry:
    def __init__(self, store, distribution):
        self.store = store
        self.distribution = distribution
        with closing(store.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS library_aliases (
                    source_id INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
                    name TEXT NOT NULL
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS library_scope_aliases (
                    source_id INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
                    parent_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
                    scope TEXT NOT NULL,
                    CHECK (source_id <> parent_id)
                )
            """)

    def _entry(self, row, active_id):
        path = Path(row["linux_root"])
        return dict(id=row["id"], identity=row["identity"], name=row["name"] or path.name or str(path),
                    linuxPath=str(path), windowsPath=windows_path(path, self.distribution),
                    lastScanAt=row["last_scan_at"], activeFileCount=row["files"], activeImageCount=row["images"],
                    activeVideoCount=row["videos"], active=row["id"] == active_id)

    def list(self, active_id, *, tree=True):
        video_suffixes = ", ".join(repr(ext) for ext in sorted(VIDEO_EXTENSIONS))
        with closing(self.store.connect_readonly()) as db:
            if tree:
                query = f"""
                    SELECT s.*, n.name, count(a.id) AS files,
                        sum(CASE WHEN a.media_kind='image' THEN 1 ELSE 0 END) AS images,
                        sum(CASE WHEN a.extension IN ({video_suffixes}) THEN 1 ELSE 0 END) AS videos
                    FROM sources s LEFT JOIN library_aliases n ON n.source_id=s.id
                    LEFT JOIN assets a ON a.source_id=s.id AND a.state='active'
                    GROUP BY s.id ORDER BY s.id
                """
            else:
                query = """SELECT s.*, n.name, NULL AS files, NULL AS images, NULL AS videos
                           FROM sources s LEFT JOIN library_aliases n ON n.source_id=s.id ORDER BY s.id"""
            entries = [self._entry(row, active_id) for row in db.execute(query)]
            for entry in entries:
                path = Path(entry["linuxPath"])
                entry["state"] = "offline" if not path.is_dir() else (
                    "indexed" if entry["lastScanAt"] or entry["activeFileCount"] else "unscanned"
                )
                if tree:
                    entry["subScopes"] = self._children(db, entry["id"], path, "")
            return entries

    def _children(self, db, source_id, directory, scope):
        names = subdirectories(directory)
        if not names:
            return []
        prefix = len(scope) + 2 if scope else 1
        path_filter = "AND relative_path COLLATE BINARY >= ? AND relative_path COLLATE BINARY < ?" if scope else ""
        bindings = (prefix, source_id, *paths_below(scope)) if scope else (prefix, source_id)
        videos = ", ".join(repr(ext) for ext in sorted(VIDEO_EXTENSIONS))
        counts = {row["name"]: row for row in db.execute(f"""
            WITH paths AS (
                SELECT substr(relative_path, ?) AS path, media_kind, extension
                FROM main.assets WHERE source_id=? AND state='active' {path_filter}
            )
            SELECT substr(path, 1, instr(path, '/') - 1) AS name,
                count(*) AS files, sum(media_kind='image') AS images,
                sum(lower(extension) IN ({videos})) AS videos
            FROM paths WHERE instr(path, '/') > 0 GROUP BY name
        """, bindings)}
        return [dict(name=name, scope=f"{scope}/{name}" if scope else name,
                     state="indexed" if name in counts else "unscanned",
                     fileCount=counts[name]["files"] if name in counts else 0,
                     activeImageCount=counts[name]["images"] if name in counts else 0,
                     activeVideoCount=counts[name]["videos"] if name in counts else 0) for name in names]

    def children(self, source_id, scope):
        source, scope, directory = self.resolve(source_id, scope)
        with closing(self.store.connect_readonly()) as db:
            return self._children(db, source["id"], directory, scope)

    def resolve(self, source_id, scope="", *, records_only=False):
        scope_parts(scope)
        with closing(self.store.connect_readonly()) as db:
            source = self.get(source_id, db=db)
            seen = set()
            while alias := db.execute(
                "SELECT parent_id,scope FROM library_scope_aliases WHERE source_id=?", (source["id"],),
            ).fetchone():
                if source["id"] in seen:
                    raise ValueError("图库别名出现循环")
                seen.add(source["id"])
                parent = self.get(alias["parent_id"], db=db)
                target = Path(parent["linux_root"]) / alias["scope"]
                if _path_key(target) != _path_key(source["linux_root"]):
                    raise ValueError("旧图库链接的目录已重绑，请核对原登记记录")
                scope = alias["scope"] + ("/" + scope if scope else "")
                source = parent
            directory = (Path(source["linux_root"]).joinpath(*scope_parts(scope)) if records_only else
                         resolve_directory(source["linux_root"], scope, allow_offline_root=True))
            return source, scope, directory

    def switcher(self, active_id, scope="", *, tree=True):
        entries = self.list(active_id, tree=tree)
        with closing(self.store.connect_readonly()) as db:
            aliases = {row["source_id"]: dict(row) for row in db.execute(
                "SELECT source_id, parent_id, scope FROM library_scope_aliases"
            )}
            legacy = []
            for entry in entries:
                if entry["id"] not in aliases:
                    continue
                has_index = db.execute("SELECT 1 FROM main.assets WHERE source_id=? LIMIT 1", (entry["id"],)).fetchone()
                manual_tables = ("manual_artwork_state", "manual_privacy_state", "review_state", "organization_state")
                has_manual = any(db.execute(f"SELECT 1 FROM main.{table} WHERE source_id=? LIMIT 1", (entry["id"],)).fetchone()
                                 for table in manual_tables)
                legacy.append(dict(entry, **aliases[entry["id"]], retainedIndex=bool(has_index),
                                   retainedManual=has_manual))
        if active_id is not None:
            source, scope, directory = self.resolve(active_id, scope)
            active_id = source["id"]
            with closing(self.store.connect_readonly()) as db:
                if scope:
                    low, high = paths_below(scope)
                    indexed = db.execute("""SELECT 1 FROM main.assets WHERE source_id=?
                        AND relative_path COLLATE BINARY >= ? AND relative_path COLLATE BINARY < ?
                        AND state='active' LIMIT 1""", (active_id, low, high)).fetchone()
                else:
                    indexed = source["last_scan_at"] or db.execute(
                        "SELECT 1 FROM main.assets WHERE source_id=? AND state='active' LIMIT 1", (active_id,),
                    ).fetchone()
            active_node = {"scope": scope, "path": str(directory),
                           "state": "offline" if not directory.is_dir() else "indexed" if indexed else "unscanned"}
        else:
            active_node = None
        entries = [dict(entry, active=entry["id"] == active_id) for entry in entries if entry["id"] not in aliases]
        return {"activeId": active_id, "activeSubScope": scope, "activeNode": active_node,
                "libraries": entries, "legacyLibraries": legacy}

    def get(self, source_id, *, db=None):
        if db is None:
            with closing(self.store.connect_readonly()) as connection:
                return self.get(source_id, db=connection)
        row = db.execute("""
            SELECT s.*, n.name FROM sources s LEFT JOIN library_aliases n ON n.source_id=s.id
            WHERE s.id=?
        """, (source_id,)).fetchone()
        if row is None:
            raise ValueError("图库未注册")
        return row

    def register(self, path, name, trash_root):
        root = catalog.resolve_source(str(local_path(path)), self.store.database_path)
        if overlaps(root, trash_root) or overlaps(root, Path(__file__).resolve().parents[1]):
            raise ValueError("图库不能与项目回收站或源码目录重叠")
        name = str(name or root.name).strip()
        if not name or len(name) > 80 or re.search(r"[\x00-\x1f\x7f]", name):
            raise ValueError("图库名称须为 1–80 个字符")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if any(overlaps(root, Path(row[0])) for row in db.execute("SELECT DISTINCT trash_root FROM trash_items")):
                raise ValueError("图库目录与已使用的回收站目录重叠")
            sources = list(db.execute("SELECT id, linux_root FROM sources ORDER BY id"))
            row = next((row for row in sources if _path_key(root) == _path_key(row["linux_root"])), None)
            if row:
                source_id = row["id"]
            else:
                parents = [row for row in sources if Path(_path_key(root)).is_relative_to(Path(_path_key(row["linux_root"])))]
                for parent in sorted(parents, key=lambda row: len(Path(row["linux_root"]).parts)):
                    scope = "/".join(root.parts[len(Path(parent["linux_root"]).parts):])
                    resolve_directory(parent["linux_root"], scope)
                    return parent["id"], scope
                identity = (windows_path(root, self.distribution).replace("\\", "")
                            if re.match(r"^/mnt/[a-z]/", str(root)) else str(root))
                if db.execute("SELECT 1 FROM sources WHERE identity=?", (identity,)).fetchone():
                    identity = "library-" + uuid4().hex
                source_id = catalog.ensure_source(db, identity, root)
                for child in sources:
                    child_root = Path(child["linux_root"])
                    if Path(_path_key(child_root)).is_relative_to(Path(_path_key(root))):
                        scope = "/".join(child_root.parts[len(root.parts):])
                        if all(visible_directory(part) for part in scope.split("/")):
                            db.execute("""INSERT INTO library_scope_aliases VALUES (?, ?, ?)
                                ON CONFLICT(source_id) DO UPDATE SET parent_id=excluded.parent_id, scope=excluded.scope
                            """, (child["id"], source_id, scope))
            db.execute("""
                INSERT INTO library_aliases VALUES (?, ?)
                ON CONFLICT(source_id) DO UPDATE SET name=excluded.name
            """, (source_id, name))
        source, scope, _ = self.resolve(source_id)
        return source["id"], scope


    def rebind(self, source_id, path, trash_root):
        root = catalog.resolve_source(str(local_path(path)), self.store.database_path)
        if overlaps(root, trash_root) or overlaps(root, Path(__file__).resolve().parents[1]):
            raise ValueError("图库不能与项目回收站或源码目录重叠")
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if any(overlaps(root, Path(row[0])) for row in db.execute("SELECT DISTINCT trash_root FROM trash_items")):
                raise ValueError("图库目录与已使用的回收站目录重叠")
            if any(_path_key(root) == _path_key(row[0]) for row in db.execute(
                "SELECT linux_root FROM sources WHERE id<>?", (source_id,),
            )):
                raise ValueError("路径已绑定到其他图库")
            if not db.execute("UPDATE sources SET linux_root=? WHERE id=?", (str(root), source_id)).rowcount:
                raise ValueError("图库未注册")
        return str(root)

    def delete(self, source_id, index_path=None):
        """Delete catalog-owned rows in foreign-key order without opening any media path."""
        with closing(self.store.connect()) as db, db:
            if index_path and Path(index_path).is_file():
                db.execute("ATTACH DATABASE ? AS ocr", (Path(index_path).resolve().as_uri() + "?mode=rw",))
                ocr_tables = {row[0] for row in db.execute("SELECT name FROM ocr.sqlite_schema")}
            else:
                ocr_tables = set()
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sources WHERE id=?", (source_id,)).fetchone():
                raise ValueError("图库未注册")
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
                if re.fullmatch(r"[a-z_][a-z_0-9]*", row[0]) and any(
                    column[1] == "source_id" for column in db.execute(f"PRAGMA table_info({row[0]})")
                )
            }
            dependencies = {table: {row[2] for row in db.execute(f"PRAGMA foreign_key_list({table})")
                                    if row[2] != table} for table in tables}
            db.execute("""DELETE FROM manual_privacy_undo_entries WHERE history_id IN
                          (SELECT id FROM manual_privacy_history WHERE source_id=?)""", (source_id,))
            db.execute("""DELETE FROM ignored_contents WHERE batch_id IN
                          (SELECT id FROM archive_batches WHERE source_id=?)""", (source_id,))
            while tables:
                leaves = tables - set().union(*(dependencies[table] for table in tables))
                if not leaves:
                    raise ValueError("图库索引存在无法安全删除的关联")
                for table in sorted(leaves):
                    db.execute(f"DELETE FROM {table} WHERE source_id=?", (source_id,))
                tables -= leaves
            if "ocr_chunks" in ocr_tables:
                if "ocr_lexical" in ocr_tables:
                    db.execute("""DELETE FROM ocr.ocr_lexical WHERE rowid IN
                                  (SELECT id FROM ocr.ocr_chunks WHERE source_id=?)""", (source_id,))
                db.execute("DELETE FROM ocr.ocr_chunks WHERE source_id=?", (source_id,))
            if "ocr_indexed_assets" in ocr_tables:
                db.execute("DELETE FROM ocr.ocr_indexed_assets WHERE source_id=?", (source_id,))
            db.execute("CREATE TABLE IF NOT EXISTS deleted_source_ids (id INTEGER PRIMARY KEY)")
            db.execute("INSERT INTO deleted_source_ids VALUES (?)", (source_id,))
            db.execute("DELETE FROM sources WHERE id=?", (source_id,))
