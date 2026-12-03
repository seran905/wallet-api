import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Barrier, Thread

from wallet import WalletServer


class WalletAPITest(unittest.TestCase):
    def setUp(self):
        self.server = WalletServer(("127.0.0.1", 0))
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.source = self.create_funded_account(1000)
        self.destination = self.create_funded_account(200)

    def request(self, method, path, payload=None):
        connection = HTTPConnection(*self.server.server_address, timeout=5)
        try:
            body = None if payload is None else json.dumps(payload)
            connection.request(method, path, body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read()
            return response.status, json.loads(body) if body else None
        finally:
            connection.close()

    def create_funded_account(self, amount):
        status, account = self.request("POST", "/accounts")
        self.assertEqual(status, 201)
        self.assertEqual(account["balance_paise"], 0)
        account_id = account["account_id"]
        self.assertEqual(
            self.request("POST", f"/accounts/{account_id}/deposits", {"amount_paise": amount}),
            (200, {"balance_paise": amount}),
        )
        return account_id

    def balance(self, account_id):
        status, body = self.request("GET", f"/accounts/{account_id}/balance")
        self.assertEqual(status, 200)
        return body["balance_paise"]

    def transfer(self, amount):
        return self.request("POST", "/transfers", {
            "from_account_id": self.source,
            "to_account_id": self.destination,
            "amount_paise": amount,
        })

    def test_transfer_updates_both_balances(self):
        self.assertEqual(self.transfer(300), (204, None))
        self.assertEqual(self.balance(self.source), 700)
        self.assertEqual(self.balance(self.destination), 500)

    def test_insufficient_funds_leaves_both_balances_unchanged(self):
        self.assertEqual(self.transfer(1001), (409, {"error": "Insufficient funds"}))
        self.assertEqual(self.balance(self.source), 1000)
        self.assertEqual(self.balance(self.destination), 200)

    def test_concurrent_transfers_conserve_money(self):
        start = Barrier(2, timeout=5)

        def transfer_together():
            start.wait()
            status, _ = self.transfer(700)
            return status

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(transfer_together) for _ in range(2)]
            self.assertCountEqual([future.result() for future in futures], [204, 409])

        self.assertEqual((self.balance(self.source), self.balance(self.destination)), (300, 900))
