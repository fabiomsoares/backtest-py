import socket

import pytest

from api.run_inputs import _PinnedHTTPSConnection, _download, _validated_url


def addresses(*values):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (value, 443)) for value in values]


def test_url_rejects_mixed_public_and_private_dns(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *args, **kwargs: addresses("8.8.8.8", "127.0.0.1")
    )
    with pytest.raises(ValueError, match="public"):
        _validated_url("https://example.com/data")


def test_https_connection_uses_validated_address_and_original_tls_hostname(monkeypatch):
    seen = []
    raw_socket = object()
    monkeypatch.setattr(
        socket,
        "create_connection",
        lambda address, timeout: (seen.append((address, timeout)) or raw_socket),
    )
    connection = _PinnedHTTPSConnection("example.com", 443, "8.8.8.8")

    class Context:
        def wrap_socket(self, raw, server_hostname):
            assert raw is raw_socket
            assert server_hostname == "example.com"
            return raw

    connection._context = Context()
    connection.connect()
    assert seen == [(("8.8.8.8", 443), 15)]


def test_redirect_is_revalidated_before_connecting(monkeypatch, tmp_path):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *args, **kwargs: addresses("127.0.0.1" if host == "localhost" else "8.8.8.8"),
    )
    connections = []

    class Redirect:
        status = 302

        def getheader(self, name):
            return "https://localhost/secret" if name == "Location" else None

    class FakeConnection:
        def __init__(self, host, port, address):
            connections.append((host, address))

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Redirect()

        def close(self):
            pass

    monkeypatch.setattr("api.run_inputs._PinnedHTTPSConnection", FakeConnection)
    with pytest.raises(ValueError, match="public"):
        _download("https://example.com/data", tmp_path / "data")
    assert connections == [("example.com", "8.8.8.8")]


def test_incomplete_download_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: addresses("8.8.8.8"))

    class Response:
        status = 200
        chunks = iter((b"abc", b""))

        def getheader(self, name):
            return "10" if name == "Content-Length" else None

        def read1(self, size):
            return next(self.chunks)

    class Connection:
        def __init__(self, *args):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr("api.run_inputs._PinnedHTTPSConnection", Connection)
    with pytest.raises(ValueError, match="incomplete"):
        _download("https://example.com/data", tmp_path / "data")
