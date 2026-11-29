"""Unit tests for the defensive InnerTube parsers (fixture-based)."""

from __future__ import annotations

from yt_commenter_stats.innertube import (
    extract_video_info,
    index_entity_payloads,
    parse_about,
    parse_browse,
    parse_comment_items,
    parse_comment_renderer,
    parse_count_text,
    parse_joined_date,
    parse_publish_date,
    text_of,
)


# --------------------------------------------------------------------------- #
# text / count / date helpers
# --------------------------------------------------------------------------- #
def test_text_of_simple():
    assert text_of({"simpleText": "hello"}) == "hello"
    assert text_of({"runs": [{"text": "a"}, {"text": "b"}]}) == "ab"
    assert text_of({"content": "c"}) == "c"
    assert text_of("d") == "d"
    assert text_of(None) == ""
    # Numbers (e.g. a bare int voteCount) stringify too.
    assert text_of(104) == "104"
    assert text_of(4.5) == "4.5"


def test_parse_count_text():
    assert parse_count_text("104K") == 104000
    assert parse_count_text("4.55M") == 4550000
    assert parse_count_text("2,570,271,276 views") == 2570271276
    assert parse_count_text("78 subscribers") == 78
    assert parse_count_text("") is None
    assert parse_count_text("no numbers") is None


def test_parse_joined_date():
    assert parse_joined_date("Joined Mar 12, 2015") == "2015-03-12"
    assert parse_joined_date("Joined February 1, 2015") == "2015-02-01"
    assert parse_joined_date("") == ""
    assert parse_joined_date("garbage") == ""


def test_parse_publish_date():
    # Locale-formatted strings (playerMicroformatRenderer.publishDate).
    assert parse_publish_date("Sep 15, 2026") == "2026-09-15"
    assert parse_publish_date("September 15, 2026") == "2026-09-15"
    assert parse_publish_date("15 Sep 2026") == "2026-09-15"
    assert parse_publish_date("15 September 2026") == "2026-09-15"
    # ISO passthrough.
    assert parse_publish_date("2026-09-15") == "2026-09-15"
    # Empty/missing input → empty string, no exception.
    assert parse_publish_date("") == ""
    assert parse_publish_date("garbage") == ""


# --------------------------------------------------------------------------- #
# comment parsing
# --------------------------------------------------------------------------- #
def _comment_renderer() -> dict:
    return {
        "commentId": "UgzKYksqeQ5gA3t0g0F4AaABAg",
        "authorEndpoint": {
            "browseEndpoint": {"browseId": "UCKrzgYonJnMd0Dk7zQXjYXw"}
        },
        "authorText": {"runs": [{"text": "@grustache4569"}]},
        "contentText": {"runs": [{"text": "I Rick rolled my class"}]},
        "publishedTimeText": {"runs": [{"text": "6 years ago (edited)"}]},
        "voteCount": {"runs": [{"text": "104K"}]},
        "replyCount": 595,
    }


def test_parse_comment_renderer():
    c = parse_comment_renderer(_comment_renderer())
    assert c["id"] == "UgzKYksqeQ5gA3t0g0F4AaABAg"
    assert c["channel_id"] == "UCKrzgYonJnMd0Dk7zQXjYXw"
    assert c["name"] == "@grustache4569"
    assert c["text"] == "I Rick rolled my class"
    assert c["relative_time"] == "6 years ago (edited)"
    assert c["like_count"] == 104000
    assert c["reply_count"] == 595


def test_parse_comment_renderer_int_vote_count():
    """The live payload carries voteCount as a bare int — the likeCount
    fallback must produce the count (text_of handles numbers)."""
    cr = _comment_renderer()
    cr["voteCount"] = 104
    c = parse_comment_renderer(cr)
    assert c["like_count"] == 104


def test_parse_comment_items_mweb_shape():
    # Current MWEB: the renderer is wrapped in {"comment": {"commentRenderer": …}}.
    items = [
        {
            "commentThreadRenderer": {
                "comment": {"commentRenderer": _comment_renderer()},
                "replies": {
                    "continuationItemRenderer": {
                        "continuationEndpoint": {"continuationCommand": {"token": "REPLYTOK"}}
                    }
                },
            }
        },
        {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {"token": "NEXTTOK"}}}},
    ]
    comments, next_token, reply_tokens = parse_comment_items(items)
    assert len(comments) == 1
    assert comments[0]["id"] == "UgzKYksqeQ5gA3t0g0F4AaABAg"
    assert next_token == "NEXTTOK"
    # Reply tokens are (top-level id, token) pairs — the thread link.
    assert reply_tokens == [("UgzKYksqeQ5gA3t0g0F4AaABAg", "REPLYTOK")]


def test_parse_comment_items_mweb_unwrapped_shape():
    # Older layout: the renderer sits directly under "comment".
    items = [
        {
            "commentThreadRenderer": {
                "comment": _comment_renderer(),
            }
        }
    ]
    comments, next_token, reply_tokens = parse_comment_items(items)
    assert len(comments) == 1
    assert next_token is None


def test_parse_comment_items_web_shape():
    items = [
        {"commentRenderer": _comment_renderer()},
        {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {"token": "T2"}}}},
    ]
    comments, next_token, _ = parse_comment_items(items)
    assert len(comments) == 1
    assert next_token == "T2"


def _entity_payload(cid: str) -> dict:
    return {
        "key": cid,
        "properties": {
            "publicInfo": {
                "author": {"channelId": "UCentity", "displayName": "@entity"},
                "publishedTime": "3 days ago",
                "likeCount": 42,
            },
            "content": {"content": "entity comment"},
            "threading": {"replyCount": 3},
        },
    }


def test_parse_comment_items_comment_view_model():
    """Newer WEB layout: commentViewModel items resolve through the page's
    entity-payload index (frameworkUpdates mutations) — no module state."""
    items = [
        {
            "commentViewModel": {
                "commentId": "cvm1",
                "properties": {"content": {"content": "ignored without payload"}},
            }
        }
    ]
    # No payloads → no comment (defensive, no crash).
    comments, next_token, reply_tokens = parse_comment_items(items)
    assert comments == []
    assert next_token is None
    assert reply_tokens == []

    payloads = index_entity_payloads({
        "frameworkUpdates": {
            "entityBatchUpdate": {
                "mutations": [
                    {"key": "cvm1", "payload": {"commentEntityPayload": _entity_payload("cvm1")}}
                ]
            }
        }
    })
    comments, _, _ = parse_comment_items(items, payloads)
    assert len(comments) == 1
    assert comments[0]["id"] == "cvm1"
    assert comments[0]["channel_id"] == "UCentity"
    assert comments[0]["name"] == "@entity"
    assert comments[0]["text"] == "entity comment"
    assert comments[0]["like_count"] == 42
    assert comments[0]["reply_count"] == 3


# --------------------------------------------------------------------------- #
# video info
# --------------------------------------------------------------------------- #
def test_extract_video_info_mweb():
    data = {
        "contents": {
            "singleColumnWatchNextResults": {
                "results": {
                    "results": {
                        "contents": [
                            {
                                "slimVideoInformationRenderer": {
                                    "title": {"runs": [{"text": "Test Video Title"}]}
                                }
                            }
                        ]
                    }
                }
            }
        },
        "engagementPanels": [
            {
                "continuationEndpoint": {
                    "continuationCommand": {"token": "RELATEDTOK"}
                }
            },
            {
                "continuationEndpoint": {
                    "continuationCommand": {"token": "COMMENTSTOK"}
                }
            },
        ],
    }
    info = extract_video_info(data)
    assert info["title"] == "Test Video Title"
    assert info["continuation"] == "COMMENTSTOK"  # last token heuristic
    assert info["comment_count"] is None


def test_extract_video_info_mweb_current_layout():
    # Regression fixture: current MWEB watch-page shape (live-validated
    # 12.10.2026) — title in videoDescriptionHeaderRenderer (description
    # panel), comment count in the comments engagement-panel header
    # (contextualInfo); no slimVideoInformationRenderer and no
    # commentsEntryPointHeaderRenderer in the response.
    title = "Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)"
    data = {
        "engagementPanels": [
            {
                "engagementPanelSectionListRenderer": {
                    "panelIdentifier": "engagement-panel-structured-description",
                    "content": {
                        "structuredDescriptionContentRenderer": {
                            "items": [
                                {
                                    "videoDescriptionHeaderRenderer": {
                                        "title": {
                                            "runs": [
                                                {
                                                    "text": title
                                                }
                                            ]
                                        },
                                        "views": {"runs": [{"text": "1,825,918,118 views"}]},
                                    }
                                }
                            ]
                        }
                    },
                }
            },
            {
                "engagementPanelSectionListRenderer": {
                    "panelIdentifier": "engagement-panel-comments-section",
                    "header": {
                        "engagementPanelTitleHeaderRenderer": {
                            "title": {"runs": [{"text": "Comments"}]},
                            "contextualInfo": {"runs": [{"text": "2.4M"}]},
                        }
                    },
                    "continuationEndpoint": {
                        "continuationCommand": {"token": "COMMENTSTOK"}
                    },
                }
            },
        ]
    }
    info = extract_video_info(data)
    assert info["title"] == title
    assert info["comment_count"] == 2400000
    assert info["continuation"] == "COMMENTSTOK"


def test_extract_video_info_mweb_carousel_fallback():
    # Fallback count source: the "Comments" carousel title's subtitle.
    data = {
        "contents": {
            "singleColumnWatchNextResults": {
                "results": {
                    "results": {
                        "contents": [
                            {
                                "itemSectionRenderer": {
                                    "contents": [
                                        {
                                            "videoMetadataCarouselViewModel": {
                                                "carouselTitles": [
                                                    {
                                                        "carouselTitleViewModel": {
                                                            "title": "Comments",
                                                            "subtitle": "1,234",
                                                        }
                                                    }
                                                ]
                                            }
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                }
            }
        },
        "engagementPanels": [
            {"continuationEndpoint": {"continuationCommand": {"token": "TOK"}}}
        ],
    }
    info = extract_video_info(data)
    assert info["comment_count"] == 1234
    assert info["continuation"] == "TOK"


def test_extract_video_info_publish_date():
    # playerMicroformatRenderer.publishDate (locale string) → ISO date.
    data = {
        "microformat": {
            "playerMicroformatRenderer": {
                "title": "Test Video",
                "publishDate": "Oct 24, 2009",
            }
        }
    }
    info = extract_video_info(data)
    assert info["title"] == "Test Video"
    assert info["published_at"] == "2009-10-24"


def test_extract_video_info_publish_date_missing():
    # No playerMicroformatRenderer / no publishDate → empty, title fallback
    # behavior unchanged.
    data = {
        "contents": {
            "singleColumnWatchNextResults": {
                "results": {
                    "results": {
                        "contents": [
                            {
                                "slimVideoInformationRenderer": {
                                    "title": {"runs": [{"text": "T"}]}
                                }
                            }
                        ]
                    }
                }
            }
        }
    }
    info = extract_video_info(data)
    assert info["title"] == "T"
    assert info["published_at"] == ""


def test_extract_video_info_web_entry_point():
    data = {
        "contents": {
            "twoColumnWatchNextResults": {
                "results": {
                    "results": {
                        "contents": [
                            {
                                "videoPrimaryInfoRenderer": {
                                    "title": {"simpleText": "Web Title"}
                                }
                            },
                            {
                                "commentsEntryPointHeaderRenderer": {
                                    "commentCount": {"simpleText": "1,234 comments"},
                                    "continuationEndpoint": {
                                        "continuationCommand": {"token": "WEBTOK"}
                                    },
                                }
                            },
                        ]
                    }
                }
            }
        }
    }
    info = extract_video_info(data)
    assert info["title"] == "Web Title"
    assert info["comment_count"] == 1234
    assert info["continuation"] == "WEBTOK"


# --------------------------------------------------------------------------- #
# browse parsing
# --------------------------------------------------------------------------- #
def test_parse_browse_mweb():
    data = {
        "header": {
            "pageHeaderRenderer": {
                "pageTitle": "Gru Stache",
                "content": {
                    "pageHeaderViewModel": {
                        "metadata": {
                            "contentMetadataViewModel": {
                                "metadataRows": [
                                    {"metadataParts": [{"text": {"content": "@grustache4569"}}]},
                                    {"metadataParts": [{"text": {"content": "78 subscribers"}}]},
                                    {"metadataParts": [{"text": {"content": "12 videos"}}]},
                                ]
                            }
                        }
                    }
                },
            }
        },
        "microformat": {
            "microformatDataRenderer": {"availableCountries": ["US", "DE"]}
        },
    }
    b = parse_browse(data)
    assert b["name"] == "Gru Stache"
    assert b["handle"] == "@grustache4569"
    assert b["subscriber_count"] == 78
    assert b["video_count"] == 12
    assert b["available_countries"] == ["US", "DE"]


# --------------------------------------------------------------------------- #
# about parsing
# --------------------------------------------------------------------------- #
def test_parse_about_new_layout():
    data = {
        "aboutChannelViewModel": {
            "subscriberCountText": "4.55M subscribers",
            "viewCountText": "2,570,271,276 views",
            "videoCountText": "345 videos",
            "joinedDateText": {"content": "Joined Feb 1, 2015"},
            "country": "United Kingdom",
            "description": "Official channel",
            "links": [
                {"title": {"content": "Site"}, "link": {"content": "https://example.com"}},
            ],
        }
    }
    a = parse_about(data)
    assert a["created_at"] == "2015-02-01"
    assert a["country"] == "United Kingdom"
    assert a["view_count"] == 2570271276
    assert a["subscriber_count"] == 4550000
    assert a["video_count"] == 345
    assert a["description"] == "Official channel"
    assert a["links"] == ["https://example.com"]


def test_parse_about_old_layout():
    data = {
        "aboutFullMetadata": {
            "joinedDateText": {"simpleText": "Joined Jan 5, 2010"},
            "country": {"simpleText": "Germany"},
            "viewCountText": {"simpleText": "1,000 views"},
            "subscriberCountText": {"simpleText": "10 subscribers"},
            "description": {"simpleText": "old desc"},
        },
        "channelMetadataRenderer": {"title": {"simpleText": "Old Channel"}},
    }
    a = parse_about(data)
    assert a["created_at"] == "2010-01-05"
    assert a["country"] == "Germany"
    assert a["view_count"] == 1000
    assert a["name"] == "Old Channel"


def test_parse_about_empty():
    a = parse_about({})
    assert a["created_at"] == ""
    assert a["country"] == ""
    assert a["view_count"] is None
    assert a["links"] == []
