"""Is a model server on this machine?

One answer for everything that needs it: the review's choice of where
code may go, and the HTTP clients, which must not send a request to a
local server through a proxy.
"""

from urllib.parse import urlsplit

from app.llm.config import LOOPBACK_HOSTS


def hostname_of(
    url: str,
) -> str:
    """The host a URL points at, lower-cased, or an empty string.

    It is the parsed host, never a piece of the text: ``localhost.evil.com``
    and ``127.0.0.1@evil.com`` are not this machine. An address without a
    scheme, such as ``localhost:11434``, is read as a host and port.
    """

    if "://" not in url:
        url = "//" + url

    try:
        return urlsplit(
            url,
        ).hostname or ""

    except ValueError:
        return ""


def is_this_machine(
    url: str,
) -> bool:
    """Whether the URL's host is this machine's own loopback address."""

    return hostname_of(url) in LOOPBACK_HOSTS


def trusts_proxy_settings(
    url: str,
) -> bool:
    """Whether a client of this server may follow the proxy settings.

    httpx follows HTTP_PROXY and the system proxy, even for localhost. Code
    sent to a server on this machine must not pass through one.
    """

    return not is_this_machine(
        url,
    )
