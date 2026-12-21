"""Create SQLite snapshots without replacing existing backups."""

from contextlib import closing
from datetime import date
from os import close
from pathlib import Path
import sqlite3
import sys
from tempfile import mkstemp


# SQLite 스냅샷 파일 생성
def snapshot_database(path, target, *, verify=False, validate=None):
    """Publish a new snapshot only after the staged copy passes its checks."""
    if target.exists():
        raise FileExistsError("백업 대상은 새 파일이어야 합니다.")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as source:
        fd, name = mkstemp(dir=target.parent, suffix=".sqlite3")
        close(fd)
        staged = Path(name)
        try:
            with closing(sqlite3.connect(staged)) as copy:
                source.backup(copy)
                if verify and (copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                               or copy.execute("PRAGMA foreign_key_check").fetchone()):
                    raise ValueError("백업의 SQLite 무결성 또는 관계를 확인해 주세요.")
                details = validate(copy) if validate is not None else None
            if sys.platform == "win32":
                staged.rename(target)
            else:
                target.hardlink_to(staged)
            return details
        finally:
            staged.unlink(missing_ok=True)


# 날짜별 중복 백업 방지
def daily_snapshot(path, directory):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (path.stem + "-" + date.today().isoformat() + ".sqlite3")
    try:
        snapshot_database(path, target, verify=True)
    except FileExistsError:
        if not target.is_file():
            raise
        return False
    return True
