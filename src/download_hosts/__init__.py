"""HTTP-native download hosts (DropDrive, FilesYard, Pixeldrain)."""

from .base import (
    DownloadHost,
    HostError,
    HostResult,
    canonical_url,
    countable_link_count,
    host_matches,
    is_cloudflare_challenge,
    is_magnet_link,
    label_fragment,
    magnet_base_link,
    with_label_fragment,
)
from .dropdrive import DropDriveHost
from .filekeeper import FileKeeperHost
from .filesyard import FilesYardHost
from .mocha import MochaHost
from .pixeldrain import PixeldrainHost
from .registry import (
    all_hosts,
    get_host,
    host_for_url,
    native_provider_names,
    register_host,
)
from .session import DownloadSession

register_host(DropDriveHost())
register_host(FilesYardHost())
register_host(PixeldrainHost())
register_host(MochaHost())
register_host(FileKeeperHost())

__all__ = [
    "DownloadHost",
    "FileKeeperHost",
    "MochaHost",
    "DownloadSession",
    "HostError",
    "HostResult",
    "all_hosts",
    "canonical_url",
    "countable_link_count",
    "get_host",
    "host_for_url",
    "host_matches",
    "is_cloudflare_challenge",
    "is_magnet_link",
    "label_fragment",
    "magnet_base_link",
    "native_provider_names",
    "register_host",
    "with_label_fragment",
]
