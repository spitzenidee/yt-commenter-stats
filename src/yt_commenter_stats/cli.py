"""CLI entry point: argparse → Config → Pipeline.

Fail-fast validation: the YouTube Data API v3 key is REQUIRED for the
YouTube modes (harvest / cross-video-only / enrich-only). It is read from
``--api-key``, else ``YOUTUBE_API_KEY`` env, else ``.env`` (via
python-dotenv, which does not override already-set variables). Without a
key those modes exit with a clear error *before any scraping*.

Mode D (``--publish``) makes no YouTube API calls and therefore does NOT
require the key; it requires the publish tokens for the selected
``--target`` (``NETLIFY_AUTH_TOKEN`` / ``GITHUB_TOKEN``, env or ``.env``).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

from .config import Config
from .pipeline import Pipeline

log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="yt-commenter-stats",
        description=(
            "Harvest the comment section of a YouTube video (commenters + "
            "comments), enrich with exact timestamps (Data API v3) and "
            "channel 'who' metadata (InnerTube), and render a static "
            "in-browser stats site."
        ),
    )
    p.add_argument("video_url", nargs="?", default=None,
                   help="YouTube video URL or 11-char id (required except with --cross-video-only)")
    p.add_argument("-o", "--output-dir", required=True,
                   help="Output directory (site, comments.db, run-config.json)")
    p.add_argument("--max-comments", type=int, default=0,
                   help="Cap comments harvested (0 = all, default 0)")
    p.add_argument("--max-commenters", type=int, default=500,
                   help="Cap commenters enriched (default 500)")
    p.add_argument("--delay", type=float, default=1.0,
                   help="Politeness delay between fetches in seconds (default 1.0)")
    p.add_argument("--concurrency", type=int, default=2,
                   help="Parallel channel fetches (default 2)")
    p.add_argument("--replies", dest="include_replies", action="store_true", default=False,
                   help="Include replies (default: no-replies)")
    p.add_argument("--no-replies", dest="include_replies", action="store_false",
                   help="Exclude replies (default)")
    p.add_argument("--sort", choices=["top", "newest"], default="top",
                   help="Comment order (default top)")
    p.add_argument("--cross-video", choices=["y", "n"], default="n",
                   help="Also fetch cross-video history inline (default n)")
    p.add_argument("--cross-video-only", action="store_true",
                   help="Mode B: cross-video add-on against an existing output dir (no video URL)")
    p.add_argument("--enrich-only", action="store_true",
                   help="Mode C: enrich the remaining (not-yet-enriched) commenters of an "
                        "existing output dir (no video URL; cap via --max-commenters)")
    p.add_argument("--publish", action="store_true",
                   help="Mode D: publish the rendered site to Netlify / GitHub Pages "
                        "(no video URL; requires --target)")
    p.add_argument("--target", choices=["netlify", "github", "both"], default=None,
                   help="Publish target (required with --publish)")
    p.add_argument("--single-file", action="store_true",
                   help="Render one self-contained index.html (all CSS/JS inlined) "
                        "instead of the multi-file site")
    p.add_argument("--cross-video-limit", type=int, default=50,
                   help="Cross-video commenters to fetch (default: top 50 by comment count; 0 = all not yet done)")
    p.add_argument("--cross-video-max-pages", type=int, default=20,
                   help="Cross-video page cap per commenter (default 20; bounds the allThreadsRelatedToChannelId scan)")
    p.add_argument("--api-key", default=None,
                   help="YouTube Data API v3 key (REQUIRED; also read from YOUTUBE_API_KEY env / .env)")
    p.add_argument("--jitter", action="store_true",
                   help="Add random jitter to the politeness delay (default: off, deterministic)")
    p.add_argument("--site-dir", default=None,
                   help="Static site template dir (default: auto-resolve)")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug logging")
    return p


def resolve_api_key(cli_key: str | None) -> str:
    """--api-key > YOUTUBE_API_KEY env > .env in the CWD (python-dotenv).

    Only the CWD's ``.env`` is loaded (no upward directory search), and
    already-set environment variables always take precedence.
    """
    load_dotenv(os.path.join(os.getcwd(), ".env"))
    key = cli_key or os.environ.get("YOUTUBE_API_KEY", "")
    return key.strip()


def resolve_token(env_name: str) -> str:
    """Resolve a publish token from the environment (``.env`` already loaded
    by :func:`resolve_api_key` — same pattern as the YouTube key).

    Tokens are never logged or persisted (redacted in run-config.json).
    """
    return os.environ.get(env_name, "").strip()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    # --- mode dispatch (flags, not subcommands) ---------------------------- #
    mode: Literal["harvest", "cross-video-only", "enrich-only", "publish"]
    if args.publish:
        if args.video_url:
            print("ERROR: --publish takes no video URL.", file=sys.stderr)
            return 2
        if not args.target:
            print("ERROR: --publish requires --target netlify|github|both.", file=sys.stderr)
            return 2
        mode = "publish"
    elif args.cross_video_only:
        if args.video_url:
            print("ERROR: --cross-video-only takes no video URL.", file=sys.stderr)
            return 2
        mode = "cross-video-only"
    elif args.enrich_only:
        if args.video_url:
            print("ERROR: --enrich-only takes no video URL.", file=sys.stderr)
            return 2
        mode = "enrich-only"
    else:
        if not args.video_url:
            print(
                "ERROR: a video URL is required (or use --cross-video-only / --enrich-only / --publish).",
                file=sys.stderr,
            )
            return 2
        mode = "harvest"
    if args.target and not args.publish:
        print("ERROR: --target is only valid with --publish.", file=sys.stderr)
        return 2

    # --- fail-fast: YouTube key required for the YouTube modes only -------- #
    # (publish mode makes no YouTube API calls — it must work without a key.)
    api_key = resolve_api_key(args.api_key)
    if mode != "publish":
        if not api_key:
            print(
                "ERROR: no YouTube Data API v3 key found.\n"
                "The key is REQUIRED (exact comment timestamps). Provide it via\n"
                "  --api-key <key>  |  YOUTUBE_API_KEY env var  |  .env file (YOUTUBE_API_KEY=...)\n"
                "See the README / GCP console for key creation steps.",
                file=sys.stderr,
            )
            return 2
        if not api_key.startswith("AIza") or len(api_key) < 30:
            # Warn without printing the key.
            log.warning("API key looks malformed (expected an 'AIza…' key) — continuing, calls may fail.")

    # --- fail-fast: publish tokens required for the selected target -------- #
    netlify_token = resolve_token("NETLIFY_AUTH_TOKEN")
    github_token = resolve_token("GITHUB_TOKEN")
    if mode == "publish":
        missing = []
        if args.target in ("netlify", "both") and not netlify_token:
            missing.append("NETLIFY_AUTH_TOKEN")
        if args.target in ("github", "both") and not github_token:
            missing.append("GITHUB_TOKEN")
        if missing:
            print(
                "ERROR: missing publish token(s): " + ", ".join(missing) + ".\n"
                "Provide them via env vars or the .env file in the CWD, e.g.\n"
                "  NETLIFY_AUTH_TOKEN=nfp_…  |  GITHUB_TOKEN=ghp_…\n"
                "See the README (Publishing) for creation steps.",
                file=sys.stderr,
            )
            return 2

    cfg = Config(
        video_url=args.video_url,
        output_dir=Path(args.output_dir),
        mode=mode,
        api_key=api_key,
        publish=args.publish,
        target=args.target or "",
        netlify_token=netlify_token,
        github_token=github_token,
        max_comments=args.max_comments,
        max_commenters=args.max_commenters,
        delay=args.delay,
        concurrency=args.concurrency,
        include_replies=args.include_replies,
        sort=args.sort,
        cross_video=args.cross_video == "y",
        cross_video_only=args.cross_video_only,
        enrich_only=args.enrich_only,
        cross_video_limit=args.cross_video_limit,
        cross_video_max_pages=args.cross_video_max_pages,
        jitter=args.jitter,
        site_dir=Path(args.site_dir) if args.site_dir else None,
        single_file=args.single_file,
    )

    try:
        Pipeline(cfg, argv=list(sys.argv[1:])).run()
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001 — top-level guard, clear message
        log.error("%s: %s", type(e).__name__, e)
        return 1
    print(f"Done. Output: {cfg.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
