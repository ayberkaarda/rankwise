import socket

import pytest

from rankwise.ingest.errors import IngestError
from rankwise.ingest.repository_uri import (
    InvalidRepositoryUri,
    is_public_address,
    parse_repository_uri,
    resolve_public_addresses,
)


@pytest.mark.parametrize(
    ("raw", "uri", "identity", "name"),
    [
        (
            "https://github.com/Owner/Repo.git",
            "https://github.com/Owner/Repo.git",
            "https://github.com/owner/repo",
            "Owner/Repo",
        ),
        (
            " https://GitHub.com:443/owner/repo/ ",
            "https://github.com/owner/repo",
            "https://github.com/owner/repo",
            "owner/repo",
        ),
        (
            "https://git.example.org:8443/Group/Sub/Repo",
            "https://git.example.org:8443/Group/Sub/Repo",
            "https://git.example.org:8443/Group/Sub/Repo",
            "Group/Sub/Repo",
        ),
    ],
)
def test_normalisation(raw: str, uri: str, identity: str, name: str) -> None:
    repository = parse_repository_uri(raw)

    assert (repository.uri, repository.identity, repository.name) == (uri, identity, name)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "http://github.com/a/b",
        "git://github.com/a/b",
        "ssh://git@github.com/a/b",
        "git@github.com:a/b",
        "file:///etc/passwd",
        "ext::sh -c id",
        "bundled:resilience",
        "/srv/repo",
        "--upload-pack=id",
        "https://user:secret@github.com/a/b",
        "https://token@github.com/a/b",
        "https://github.com/a/b?token=x",
        "https://github.com/a/b#x",
        "https://github.com",
        "https://github.com/",
        "https://github.com/.git",
        "https://github.com/a/../b",
        "https://github.com/a\\b",
        "https://github.com/a b",
        "https://github.com/a/b\nhttps://x",
        "https://github.com:99999/a/b",
        "https://localhost/a/b",
        "https://db/a/b",
        "https://printer.local/a/b",
        "https://metadata.google.internal/a/b",
        "https://127.0.0.1/a/b",
        "https://127.1/a/b",
        "https://2130706433/a/b",
        "https://0x7f.0x0.0x0.0x1/a/b",
        "https://[::1]/a/b",
        "https://8.8.8.8/a/b",
        "https://g\u0131thub.com/a/b",
        "https://github.com/" + "a" * 2048,
    ],
)
def test_refused_addresses(raw: str) -> None:
    with pytest.raises(InvalidRepositoryUri) as error:
        parse_repository_uri(raw)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("140.82.121.4", True),
        ("2606:50c0:8000::153", True),
        ("64:ff9b::8c52:7904", True),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("172.17.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),  # noqa: S104 - an address to refuse
        ("224.0.0.1", False),
        ("255.255.255.255", False),
        ("::1", False),
        ("::", False),
        ("fe80::1", False),
        ("fd00::1", False),
        ("ff02::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:10.0.0.1", False),
        ("64:ff9b::7f00:1", False),
        ("2002:7f00:1::", False),
        # A public address stays refused inside a wrapper that some routers would unwrap.
        ("2002:8c52:7904::1", False),
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2", False),
        ("::ffff:140.82.121.4", False),
        ("::140.82.121.4", False),
        ("64:ff9b::a00:1", False),
        ("64:ff9b::6440:1", False),
        ("64:ff9b::a9fe:a9fe", False),
        ("64:ff9b::c058:6301", False),
        ("64:ff9b:1::8c52:7904", False),
        ("192.88.99.1", False),
        ("fec0::1", False),
        ("feff::1", False),
        ("fe80::1%1", False),
        ("ff0e::1", False),
        ("239.255.255.250", False),
        ("233.252.0.1", False),
        ("100.127.255.255", False),
        ("198.18.0.1", False),
        ("240.0.0.1", False),
        ("192.0.2.1", False),
        ("2001:db8::1", False),
        ("3fff::1", False),
        ("100::1", False),
        ("5f00::1", False),
        ("4000::1", False),
    ],
)
def test_public_addresses(address: str, public: bool) -> None:
    assert is_public_address(address) is public


def _resolve_to(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    def getaddrinfo(host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (item, port)) for item in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


def test_one_private_address_refuses_the_host(monkeypatch: pytest.MonkeyPatch) -> None:
    for private in ("10.0.0.1", "fec0::1", "64:ff9b::a00:1"):
        _resolve_to(monkeypatch, "140.82.121.4", "2606:50c0:8000::153", private)

        with pytest.raises(IngestError, match="not a public address"):
            resolve_public_addresses("example.com", 443)


def test_resolved_addresses_are_returned_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _resolve_to(monkeypatch, "140.82.121.4", "140.82.121.4")

    assert resolve_public_addresses("example.com", 443) == ["140.82.121.4"]
