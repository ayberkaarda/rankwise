"""Decide which repository addresses may be contacted.

The server fetches whatever a caller names, so an address must not reach anything the caller could
not reach directly: only HTTPS, only names that resolve to public addresses, and no credentials.
"""

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from rankwise.ingest.errors import IngestError

_MAX_URI_LENGTH = 2048
_HTTPS_PORT = 443
# The last label must start with a letter. That also refuses every spelling of an IP address
# (127.1, 0x7f.0x1, 2130706433), and requiring two labels refuses localhost and Compose services.
_HOST = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]"
)
_PATH = re.compile(r"(?:/[A-Za-z0-9._~%+@-]+)+")
_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan")
# These hosts ignore case in repository paths.
_CASE_INSENSITIVE_HOSTS = frozenset({"github.com", "gitlab.com", "bitbucket.org", "codeberg.org"})
# The only part of IPv6 that is assigned for public use. Everything else is special in some way,
# including the deprecated site-local addresses, which the standard library calls global.
_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")
# IPv4 addresses that a NAT64 gateway translates to, as they appear on networks without IPv4.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Relays from IPv4 to 6to4, deprecated. The standard library calls them global.
_6TO4_RELAYS = ipaddress.ip_network("192.88.99.0/24")


class InvalidRepositoryUri(ValueError):  # noqa: N818 - reads better where it is raised
    """The address is not acceptable. The message is meant for the caller."""


@dataclass(frozen=True, slots=True)
class RepositoryUri:
    uri: str
    identity: str
    name: str
    host: str
    port: int


def parse_repository_uri(raw: str) -> RepositoryUri:
    """Validate and normalise an address without contacting anything."""
    if len(raw) > _MAX_URI_LENGTH or not raw.isascii() or not raw.isprintable():
        raise InvalidRepositoryUri("uri must be a printable ASCII URL of at most 2048 characters")
    try:
        parts = urlsplit(raw.strip())
        port = parts.port or _HTTPS_PORT
    except ValueError:
        raise InvalidRepositoryUri("uri is not a valid URL") from None
    if parts.scheme != "https":
        raise InvalidRepositoryUri("uri must use https")
    if "@" in parts.netloc:
        raise InvalidRepositoryUri("uri must not contain credentials")
    if "?" in raw or "#" in raw:
        raise InvalidRepositoryUri("uri must not have a query or a fragment")
    host = (parts.hostname or "").rstrip(".")
    if not _HOST.fullmatch(host) or host.endswith(_PRIVATE_SUFFIXES):
        raise InvalidRepositoryUri("uri must name a public host")
    path = parts.path.rstrip("/")
    if not _PATH.fullmatch(path) or {".", ".."} & set(path.split("/")):
        raise InvalidRepositoryUri("uri must include the path of a repository")

    origin = f"https://{host}" if port == _HTTPS_PORT else f"https://{host}:{port}"
    name = path.removesuffix(".git").strip("/")
    if not name:
        raise InvalidRepositoryUri("uri must include the path of a repository")
    identity_path = name.lower() if host in _CASE_INSENSITIVE_HOSTS else name
    return RepositoryUri(
        uri=origin + path, identity=f"{origin}/{identity_path}", name=name, host=host, port=port
    )


def is_public_address(address: str) -> bool:
    """Tell whether an address belongs to the public internet, whatever wraps it."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _NAT64:
            return is_public_address(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        # Other ways to wrap an IPv4 address have no use on a public Git host.
        if ip not in _GLOBAL_UNICAST or ip.sixtofour or ip.teredo:
            return False
    elif ip in _6TO4_RELAYS:
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def resolve_public_addresses(host: str, port: int) -> list[str]:
    """Resolve a host once. The caller must connect to exactly these addresses."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise IngestError("The repository host could not be found") from None
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses or not all(is_public_address(address) for address in addresses):
        raise IngestError("The repository host is not a public address")
    return addresses
