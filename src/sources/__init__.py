"""Game download source providers."""

from .base import SourceError, SourceProvider
from .fitgirl import FitGirlProvider
from .registry import (
    ALL_SOURCE_ID,
    all_providers,
    default_provider,
    enabled_providers,
    get_provider,
    provider_for_url,
    register,
)
from .steamrip import SteamRipProvider

register(FitGirlProvider())
register(SteamRipProvider())

__all__ = [
    "SourceError",
    "SourceProvider",
    "FitGirlProvider",
    "SteamRipProvider",
    "ALL_SOURCE_ID",
    "register",
    "all_providers",
    "enabled_providers",
    "get_provider",
    "default_provider",
    "provider_for_url",
]
