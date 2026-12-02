import json
import sqlite3
from dataclasses import asdict, dataclass

from delivery.origins import ReleaseOrigin, freeze_release_origins
from editions.resolve import iter_draft_samples
from qualification.decision import PublicationBasis, ReceiptUse


@dataclass(frozen=True)
class ReleasePackage:
    draft_id: int
    sample_rate: int
    samples: tuple[int, ...]
    origins: tuple[ReleaseOrigin, ...]
    receipt_ids: tuple[str, ...]
    receipt_uses: tuple[ReceiptUse, ...] | None = None


def _uses(basis: PublicationBasis) -> tuple[ReceiptUse, ...] | None:
    # Only a release that draws on in-progress live evidence gains the field;
    # once present it lists every use of that release, in receipt_ids order.
    if not any(use.receipt_id in basis.live_receipt_ids for use in basis.receipt_uses):
        return None
    return basis.receipt_uses


def build_release_package(db: sqlite3.Connection, basis: PublicationBasis) -> ReleasePackage:
    draft = basis.draft
    timeline = draft.timeline
    samples = tuple(iter_draft_samples(db, timeline, 0, timeline.length))
    origins = freeze_release_origins(timeline, len(samples))
    return ReleasePackage(draft.draft_id, timeline.sample_rate, samples, origins,
                          basis.receipt_ids, _uses(basis))


def package_dict(package: ReleasePackage) -> dict:
    payload = {
        'draft_id': package.draft_id,
        'sample_rate': package.sample_rate,
        'samples': package.samples,
        'origins': [asdict(origin) for origin in package.origins],
        'receipt_ids': package.receipt_ids,
    }
    if package.receipt_uses is not None:
        payload['receipt_uses'] = [
            {'receipt_id': use.receipt_id, 'used': list(use.used)}
            for use in package.receipt_uses
        ]
    return payload


def encode_package(package: ReleasePackage) -> str:
    return json.dumps(package_dict(package), separators=(',', ':'))


def decode_package(document: str) -> ReleasePackage:
    payload = json.loads(document)
    uses = payload.get('receipt_uses')
    return ReleasePackage(
        payload['draft_id'], payload['sample_rate'], tuple(payload['samples']),
        tuple(ReleaseOrigin(**item) for item in payload['origins']),
        tuple(payload['receipt_ids']),
        None if uses is None else tuple(ReceiptUse(item['receipt_id'], tuple(item['used'])) for item in uses),
    )
