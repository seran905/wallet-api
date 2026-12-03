import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from uuid import uuid4


class WalletError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Wallet:
    def __init__(self):
        self._balances = {}
        self._lock = Lock()

    def create_account(self):
        account_id = uuid4().hex
        with self._lock:
            self._balances[account_id] = 0
        return account_id

    def balance(self, account_id):
        with self._lock:
            return self._get_balance(account_id)

    def deposit(self, account_id, amount):
        self._validate_amount(amount)
        with self._lock:
            balance = self._get_balance(account_id) + amount
            self._balances[account_id] = balance
            return balance

    def transfer(self, source_id, destination_id, amount):
        self._validate_amount(amount)
        if not all(
            isinstance(account_id, str) and account_id
            for account_id in (source_id, destination_id)
        ):
            raise WalletError(HTTPStatus.BAD_REQUEST, "Both account IDs are required")
        if source_id == destination_id:
            raise WalletError(HTTPStatus.BAD_REQUEST, "Use two different accounts")

        with self._lock:
            source_balance = self._get_balance(source_id)
            destination_balance = self._get_balance(destination_id)
            if amount > source_balance:
                raise WalletError(HTTPStatus.CONFLICT, "Insufficient funds")
            new_source_balance = source_balance - amount
            new_destination_balance = destination_balance + amount
            self._balances[source_id] = new_source_balance
            self._balances[destination_id] = new_destination_balance

    def _get_balance(self, account_id):
        try:
            return self._balances[account_id]
        except KeyError:
            raise WalletError(HTTPStatus.NOT_FOUND, "Account not found") from None

    @staticmethod
    def _validate_amount(amount):
        if type(amount) is not int or amount <= 0:
            raise WalletError(HTTPStatus.BAD_REQUEST, "amount_paise must be a positive integer")


class WalletHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle_request()

    def do_POST(self):
        self._handle_request()

    def _handle_request(self):
        try:
            status, payload = self._route()
        except WalletError as error:
            status, payload = error.status, {"error": str(error)}

        self.send_response(status)
        if payload is None:
            self.end_headers()
            return

        body = json.dumps(payload).encode("utf-8")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _route(self):
        wallet = self.server.wallet
        path = self.path.partition("?")[0]
        account_route = re.fullmatch(r"/accounts/([^/]+)/(balance|deposits)", path)

        if self.command == "POST" and path == "/accounts":
            return HTTPStatus.CREATED, {"account_id": wallet.create_account(), "balance_paise": 0}
        if self.command == "POST" and path == "/transfers":
            data = self._read_json()
            wallet.transfer(
                data.get("from_account_id"),
                data.get("to_account_id"),
                data.get("amount_paise"),
            )
            return HTTPStatus.NO_CONTENT, None
        if account_route:
            account_id, action = account_route.groups()
            if self.command == "GET" and action == "balance":
                return HTTPStatus.OK, {"balance_paise": wallet.balance(account_id)}
            if self.command == "POST" and action == "deposits":
                amount = self._read_json().get("amount_paise")
                return HTTPStatus.OK, {"balance_paise": wallet.deposit(account_id, amount)}
        raise WalletError(HTTPStatus.NOT_FOUND, "Route not found")

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise WalletError(HTTPStatus.BAD_REQUEST, "Invalid Content-Length") from None
        if length > 4096:
            raise WalletError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body exceeds 4096 bytes")
        if length <= 0:
            raise WalletError(HTTPStatus.BAD_REQUEST, "A JSON object is required")
        body = self.rfile.read(length)
        if len(body) != length:
            raise WalletError(HTTPStatus.BAD_REQUEST, "Incomplete request body")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise WalletError(HTTPStatus.BAD_REQUEST, "Invalid JSON") from None
        if not isinstance(data, dict):
            raise WalletError(HTTPStatus.BAD_REQUEST, "A JSON object is required")
        return data


class WalletServer(ThreadingHTTPServer):
    def __init__(self, address):
        self.wallet = Wallet()
        super().__init__(address, WalletHandler)


if __name__ == "__main__":
    with WalletServer(("127.0.0.1", 8000)) as server:
        print("Wallet API listening on http://127.0.0.1:8000", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
