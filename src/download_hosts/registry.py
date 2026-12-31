"""Registry of HTTP-native download hosts."""

from __future__ import annotations

from .base import DownloadHost

_HOSTS: dict[str, DownloadHost] = {}


def register_host(host: DownloadHost) -> None:
    _HOSTS[host.host_id] = host


def all_hosts() -> list[DownloadHost]:
    return list(_HOSTS.values())


def get_host(host_id: str) -> DownloadHost | None:
    return _HOSTS.get(host_id)


def host_for_url(url: str) -> DownloadHost | None:
    for host in _HOSTS.values():
        if host.matches(url):
            return host
    return None


def native_provider_names() -> tuple[str, ...]:
    names: list[str] = []
    for host in _HOSTS.values():
        names.extend(host.link_providers)
    return tuple(names)
