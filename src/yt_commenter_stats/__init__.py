"""yt-commenter-stats: deterministic YouTube video commenter account stats.

Harvests the comment section of a YouTube video (commenters + comments),
enriches comments with exact timestamps (Data API v3) and commenters with
'who' metadata (InnerTube), and renders a static in-browser stats site.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    # pyproject.toml is the single source of truth for the version — read
    # it from the installed package metadata (no duplicated literal here).
    __version__ = version("yt-commenter-stats")
except PackageNotFoundError:  # running from a checkout without an install
    __version__ = "0.0.0"
