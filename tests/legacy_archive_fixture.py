"""Seed historical archive rows for the shared projections that still read them."""

from pathlib import Path


def seed_legacy_archive(db, identity, batch, shas, archive_root, *, category):
    source_id, root = db.execute("SELECT id, linux_root FROM sources WHERE identity=?", (identity,)).fetchone()
    batch_id = db.execute("""
        INSERT INTO archive_batches (source_id, name, category, archive_root, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'completed', 'fixture', 'fixture')
    """, (source_id, batch, category, str(archive_root))).lastrowid
    for sha in shas:
        for relative, size in db.execute(
            "SELECT relative_path, size_bytes FROM assets WHERE source_id=? AND sha256=? AND state='active'",
            (source_id, sha),
        ).fetchall():
            target = Path(archive_root) / batch / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (Path(root) / relative).rename(target)
            db.execute("""
                INSERT INTO archive_items (batch_id, source_id, sha256, original_relative_path, size_bytes, state)
                VALUES (?, ?, ?, ?, ?, 'archived')
            """, (batch_id, source_id, sha, relative, size))
        db.execute("UPDATE assets SET state='missing' WHERE source_id=? AND sha256=?", (source_id, sha))
        db.execute("INSERT INTO ignored_contents(sha256, reason, batch_id, created_at) VALUES (?, 'archived', ?, 'fixture')",
                   (sha, batch_id))
    db.commit()
    return batch_id
