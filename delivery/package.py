import json
import sqlite3
from dataclasses import asdict, dataclass

from delivery.origins import ReleaseOrigin, freeze_release_origins
from editions.resolve import iter_draft_samples
from qualification.decision import PublicationBasis


@dataclass(frozen=True)
class ReleasePackage:
    draft_id: int
    sample_rate: int
    samples: tuple[int, ...]
    origins: tuple[ReleaseOrigin, ...]
    receipt_ids: tuple[str, ...]


def build_release_package(db: sqlite3.Connection, basis: PublicationBasis) -> ReleasePackage:
    draft = basis.draft
    timeline = draft.timeline
    samples = tuple(iter_draft_samples(db, timeline, 0, timeline.length))
    origins = freeze_release_origins(timeline, len(samples))
    return ReleasePackage(draft.draft_id, timeline.sample_rate, samples, origins, basis.receipt_ids)


def encode_package(package: ReleasePackage) -> str:
    return json.dumps(asdict(package), separators=(',', ':'))


def decode_package(document: str) -> ReleasePackage:
    payload = json.loads(document)
    return ReleasePackage(
        payload['draft_id'], payload['sample_rate'], tuple(payload['samples']),
        tuple(ReleaseOrigin(**item) for item in payload['origins']),
        tuple(payload['receipt_ids']),
    )
