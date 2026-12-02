import sqlite3
from dataclasses import dataclass

from delivery.package import ReleasePackage, build_release_package, encode_package
from qualification.decision import decide_publication


@dataclass(frozen=True)
class IssuedRelease:
    release_id: int
    package: ReleasePackage


def create_releases_schema(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS releases (
            release_id INTEGER PRIMARY KEY,
            package_json TEXT NOT NULL
        )
    ''')


def issue_release(db: sqlite3.Connection, draft_id: int) -> IssuedRelease:
    with db:
        db.execute('BEGIN IMMEDIATE')
        basis = decide_publication(db, draft_id)
        package = build_release_package(db, basis)
        cursor = db.execute('INSERT INTO releases (package_json) VALUES (?)', (encode_package(package),))
        return IssuedRelease(cursor.lastrowid, package)
