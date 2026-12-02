# Loopback preview and controllable receiver for the audio review service.
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread

from delivery.__main__ import _exchange, _expect, connect_database, initialize_database
from delivery.__main__ import main as delivery_main
from delivery.http import serve_http
from editions.edit import CutSpec
from editions.freeze import freeze_draft
from playback.output import LocalSampleSink


class GatedSink(LocalSampleSink):
    def __init__(self, blocked_beat):
        super().__init__()
        self.blocked_beat = blocked_beat
        self.entered = Event()
        self.resume = Event()
        self.attempts = []

    def accept(self, beat, sample):
        self.attempts.append((beat, sample))
        if beat == self.blocked_beat:
            self.entered.set()
            if not self.resume.wait(20):
                raise TimeoutError("receiver gate was not released")
        return super().accept(beat, sample)


def _preflight(path):
    initialize_database(path)
    gate = GatedSink(1)
    receivers = Queue()
    receivers.put(LocalSampleSink())
    receivers.put(gate)
    with serve_http(lambda: connect_database(path), sink_factory=receivers.get_nowait) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            cut = {"recording_id": "A", "start": 1, "end": 4}
            draft = _exchange(base, "/drafts", 201, {"cuts": [cut]})
            target = {"draft_id": draft["draft_id"]}
            coverage_path = "/drafts/{}/coverage".format(draft["draft_id"])
            tail = dict(target, request_id="tail", start=1, end=3)
            _expect(_exchange(base, "/listens", 200, tail)["delivered"], [1, 3])
            request = dict(target, request_id="q", start=0, end=3)
            with ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(_exchange, base, "/listens", 200, request)
                try:
                    _expect(gate.entered.wait(5), True)
                    _expect(gate.received, [(0, 4)])
                    waiting = _exchange(base, coverage_path, 200)
                    _expect(waiting["missing"], [[0, 1]])
                    _exchange(base, "/listens/q", 404)
                finally:
                    gate.resume.set()
                receipt = result.result(timeout=10)
            _expect(gate.attempts, [(0, 4), (1, 6), (2, 8)])
            _expect(receipt["delivered"], [0, 3])
            complete = _exchange(base, coverage_path, 200)
            _expect(complete["missing"], [])
            release = _exchange(base, "/releases", 201, target)
            _expect(release["samples"], [4, 6, 8])
            _expect(release["receipt_ids"], ["q"])
            original = _exchange(base, "/releases/{}".format(release["release_id"]), 200)
            _expect(original, release)
        finally:
            server.shutdown()
            worker.join()
    print(json.dumps({"waiting": waiting, "complete": complete, "release": release}, ensure_ascii=False))


def _preview(host, port):
    if host != "127.0.0.1":
        raise ValueError("preview must bind to 127.0.0.1")
    path = Path("runtime-preview.sqlite3")
    initialize_database(path)
    with closing(connect_database(path)) as db:
        if db.execute("SELECT 1 FROM drafts WHERE draft_id = 1").fetchone() is None:
            freeze_draft(db, [CutSpec("A", 1, 4)])
    return delivery_main(["serve", "--db", str(path), "--port", str(port)])


def main():
    parser = argparse.ArgumentParser(description="Audio review fixture and preview")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preflight")
    preview = commands.add_parser("serve")
    preview.add_argument("host")
    preview.add_argument("port", type=int)
    args = parser.parse_args()
    if args.command == "serve":
        return _preview(args.host, args.port)
    with TemporaryDirectory(prefix="archive-gate-") as directory:
        _preflight(Path(directory) / "archive.sqlite3")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
