"""Run configuration: a single dataclass built from CLI args.

The resolved config (with the API key redacted) is documented in the output
directory as ``run-config.json`` for every run.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

REDACTED = "<redacted>"


@dataclass
class Config:
    # --- input ---
    video_url: str | None = None  # required for harvest mode
    output_dir: Path = field(default_factory=Path)
    mode: Literal["harvest", "cross-video-only", "enrich-only", "publish"] = "harvest"

    # --- API key (required for harvest/cross-video/enrich; never persisted) ---
    api_key: str = ""

    # --- publish (mode D; no YouTube calls, no API key needed) ---
    publish: bool = False  # mode D: publish the rendered site
    # 'netlify' | 'github' | 'both' (required with publish); "" = unset.
    target: Literal["netlify", "github", "both", ""] = ""
    netlify_token: str = ""  # NETLIFY_AUTH_TOKEN (env / .env; never persisted)
    github_token: str = ""  # GITHUB_TOKEN classic PAT w/ repo scope (never persisted)

    # --- harvest (mode A) ---
    max_comments: int = 0  # 0 = all
    max_commenters: int = 500  # enrichment cap
    delay: float = 1.0  # politeness delay between fetches (seconds)
    concurrency: int = 2  # parallel channel fetches
    include_replies: bool = False
    sort: str = "top"  # 'top' | 'newest'

    # --- cross-video (mode A inline / mode B) ---
    cross_video: bool = False  # inline cross-video during harvest
    cross_video_only: bool = False  # separate later run against an existing dir
    enrich_only: bool = False  # mode C: enrich the remaining (unenriched) commenters
    cross_video_limit: int = 50  # 0 = all not yet done
    cross_video_max_pages: int = 20  # page cap per commenter (best-effort bound)

    # --- misc ---
    jitter: bool = False  # optional random jitter on the politeness delay
    site_dir: Path | None = None  # explicit static-site template dir
    single_file: bool = False  # render one self-contained index.html (all CSS/JS inlined)

    # ------------------------------------------------------------------ #
    def resolved(self) -> dict:
        """Plain-dict view of the config (for run-config.json)."""
        d = asdict(self)
        d["output_dir"] = str(self.output_dir)
        d["site_dir"] = str(self.site_dir) if self.site_dir else None
        return d

    def resolved_redacted(self) -> dict:
        """Config dict with all credentials redacted (safe to persist)."""
        d = self.resolved()
        d["api_key"] = REDACTED
        d["netlify_token"] = REDACTED
        d["github_token"] = REDACTED
        return d
