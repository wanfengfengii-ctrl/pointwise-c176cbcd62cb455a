import sqlite3

from delivery.issue import IssuedRelease
from delivery.package import decode_package


class ReleaseNotFound(LookupError):
    pass


def retrieve_release(db: sqlite3.Connection, release_id: int) -> IssuedRelease:
    if not 0 < release_id < 2**63:
        raise ReleaseNotFound(release_id)
    row = db.execute('SELECT package_json FROM releases WHERE release_id = ?', (release_id,)).fetchone()
    if row is None:
        raise ReleaseNotFound(release_id)
    return IssuedRelease(release_id, decode_package(row[0]))
