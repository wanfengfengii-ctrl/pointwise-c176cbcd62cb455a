from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import quote

from tests.support import ServiceCase


class ServiceTests(ServiceCase):
    def test_concurrent_retries_deliver_once(self):
        draft = self.freeze(('A', 1, 4))
        ready = Barrier(2, timeout=5)

        def request():
            ready.wait()
            return self.listen(draft, 'concurrent', 0, 3)

        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(request) for _ in range(2)]
            first, second = [future.result(timeout=20) for future in pending]
        self.assertEqual(first, second)
        self.assertEqual(first['samples'], [4, 6, 8])
        self.assertEqual(self.receipt('concurrent'), first)
        self.assertEqual(len(self.observed), 1)
        self.assertEqual(self.observed[0].receiver.received, [(0, 4), (1, 6), (2, 8)])
        self.assertEqual(self.count('receipts'), 1)

    def test_encoded_receipt_id(self):
        draft = self.freeze(('A', 0, 1))
        request_id = '甲席/第一场?'
        receipt = self.listen(draft, request_id, 0, 1)
        self.assertEqual(self.receipt(quote(request_id, safe='')), receipt)

    def test_bad_json_creates_no_state(self):
        count = self.count('recordings')
        for data in (b'{', b'[]', b'{"sample_rate":NaN}', b'\xff'):
            with self.subTest(data=data):
                status, error = self.raw('POST', '/recordings', data)
                self.assertEqual(status, 400)
                self.assertEqual(error['error'], 'bad_request')
        self.assertEqual(self.count('recordings'), count)
