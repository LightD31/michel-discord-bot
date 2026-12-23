"""Every collection the bot writes, and what becomes of the member ids it holds.

``/mes-donnees`` missed nine fields once (a giveaway's host, a member's vote
reminders…), because nothing said which collections it had to know. This table
does, and two tests hold it:

* ``tests/test_userdata_stores.py``: a collection the code names is declared here;
* ``tests/test_mongo_userdata.py``: a database with a member in every field below
  is forgotten, and only the fields saying "kept" may still name them.

A field is a path in the document, lists skipped; ``votes.*`` is a map keyed by
member id. ``{}``: the collection holds no member id. A field about the member
that says "kept" needs its reason in :mod:`features.userdata.summary` (or its
line in ``Privacy.md``, for what the dashboard and the bot keep about their own
running).
"""

from __future__ import annotations

STORES: dict[str, dict[str, str]] = {
    # The member's alone
    "xp": {"_id": "deleted"},
    "xp_events": {"user_id": "deleted"},
    "xp_monthly": {"_id.user_id": "deleted"},
    "birthday": {"user": "deleted"},
    "task_reminders": {"user_id": "deleted"},
    "zerator247_reminders": {"_id": "deleted"},
    "reminders": {"user_ids": "deleted, and through Spotify's hook in memory"},
    "coloc_reminders": {
        "data.*": "deleted through ZUnivers' hook",
        "ninja_users": "deleted through ZUnivers' hook",
        "ninja_strategies.*": "deleted through ZUnivers' hook",
    },
    "feur_stats": {"_id": "deleted"},
    "feur_events": {"user_id": "deleted"},
    "users": {"_id": "deleted"},
    "achievements": {"_id": "deleted", "user_id": "deleted"},
    "welcome_greetings": {"member_id": "deleted", "greeters": "deleted"},
    "ai_usage": {"_id": "deleted"},
    # Shared with others
    "polls": {"author_id": "anonymised", "votes.*": "anonymised"},
    "suggestions": {
        "author_id": "anonymised",
        "decided_by": "anonymised",
        "votes.*": "anonymised",
    },
    "playlistItemsFull": {"added_by": "anonymised"},
    "votes": {"added_by": "anonymised", "votes.*": "anonymised", "first_voters": "deleted"},
    "addwithvotes": {"author_id": "anonymised", "votes.*": "anonymised"},
    "ai_comparisons": {"asker_id": "anonymised", "votes.*": "anonymised"},
    "starboard": {"author_id": "anonymised"},
    "role_menus": {"created_by": "anonymised"},
    "confrerie_drafts": {"submitter_id": "anonymised"},
    "giveaways": {"host_id": "anonymised", "winners": "anonymised", "entrants": "deleted"},
    "xp_seasons": {"top.user_id": "anonymised"},
    # Tricount: kept while a balance of the member is open
    "tricount_groups": {"members": "deleted once settled", "creator": "anonymised once settled"},
    "tricount_expenses": {
        "payer": "anonymised once settled",
        "added_by": "anonymised once settled",
        "participants": "anonymised once settled",
    },
    "tricount_recurring": {
        "payer": "anonymised once settled, and stopped",
        "added_by": "anonymised once settled, and stopped",
    },
    # Secret Santa: a draw already made is other people's gifts
    "secret_santa_sessions": {  # pragma: allowlist secret
        "participants": "deleted before the draw, kept after",
        "created_by": "kept until the draw, anonymised after",
    },
    "secret_santa_participants": {"_id": "deleted", "user_id": "deleted"},
    "secret_santa_banned_pairs": {"pairs": "deleted before the draw, kept after"},
    "secret_santa_draw_results": {"results": "kept"},
    # Moderation records
    "infractions": {"user_id": "kept", "moderator_id": "kept"},
    "reports": {
        "author_id": "kept",
        "handled_by": "kept",
        "reporters.user_id": "anonymised",
    },
    # The bot's and the dashboard's own running
    "member_purges": {
        "_id": "kept until the deletion it plans",
        "user_id": "kept until the deletion it plans",
    },
    "spotify_vote_cooldowns": {"_id": "kept a few seconds, then expired by MongoDB"},
    "dashboard_audit": {"user_id": "kept one year (Privacy.md §4)"},
    "webui_sessions": {"user_id": "kept 24 hours (Privacy.md §4)"},
    "config_history": {"settings": "kept 90 days: what the admins wrote (Privacy.md §4)"},
    # No member id
    "achievements_state": {},
    "bot_messages": {},
    "coloc_events": {},
    "gazette_editions": {},
    "guild_purges": {},
    "infractions_meta": {},
    "mdi_matches": {},
    "mirror_state": {},
    "mirror_tracks": {},
    "olympics_state": {},
    "playlist_removed": {},
    "rss": {},
    "snapshot": {},
    "suggestions_meta": {},
    "twitch_emotes_*": {},
    "twitch_streamer_state": {},
    "uptime_monitors": {},
    "vlrgg_live": {},
    "vlrgg_reminders": {},
    "vote_infos": {},
    "xp_rollups": {},
    "xp_totals": {},
    "youtube": {},
    "zevent_state": {},
}

__all__ = ["STORES"]
