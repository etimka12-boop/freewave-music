"""Unit tests for FreeWave My Wave v7 precision, junk filtering, and anti-drift fixes."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bot import catalog, matching, recs
from bot.catalog import CatalogTrack
from bot.db import Database


class TestJunkFiltersV7(unittest.TestCase):
    def test_rejects_intros_promos_car_edits_and_unicode_bots(self) -> None:
        bad_cases = [
            ("V $ X V PRiNCE", "NOVЫЙ (Intro)", 150),
            ("T-Fest", "Outro", 130),
            ("Artist", "Track (Skit)", 120),
            ("Artist", "Track (Интро)", 120),
            ("Гигабайты Историй", "Гио ПиКа - Приглашение на 16 февраля.Клуб HOST/18.00", 120),
            ("ГАНГСТЕР ГАНГ", "Hippie Sabotage - Devil Eyes / 350Z Showtime", 150),
            ("$𝕃𝔸𝕐𝔼ℝ𝕫", "xxxmanera — Never Broke Again", 150),
            ("Short Artist", "Too Short", 58),
            ("Long Artist", "Ten Min Mix", 620),
        ]
        for artist, title, dur in bad_cases:
            with self.subTest(artist=artist, title=title):
                self.assertTrue(matching.is_junk_recommendation(artist, title, dur))

    def test_keeps_legitimate_tracks(self) -> None:
        good_cases = [
            ("Kizaru", "Plug", 160),
            ("GOKILLA, JEKAJIO", "Bishkek - Saint P", 180),
            ("Daft Punk", "Around the World — Radio Edit", 200),
            ("Big Baby Tape, Aarne", "Supersonic", 164),
            ("Metox", "Metox - Фейк", 170),
        ]
        for artist, title, dur in good_cases:
            with self.subTest(artist=artist, title=title):
                self.assertFalse(matching.is_junk_recommendation(artist, title, dur))

    def test_reupload_title_helper(self) -> None:
        self.assertTrue(matching.is_reupload_title("Glass Cage", "Xcho - Ты и Я"))
        self.assertFalse(matching.is_reupload_title("Metox", "Metox - Фейк"))
        self.assertFalse(matching.is_reupload_title("Artist", "Song - Part 2"))


class _FakeResp:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class TestCatalogFilteringV7(unittest.IsolatedAsyncioTestCase):
    async def test_ytm_radio_filters_ugc_reupload_and_enforces_atv_only(self) -> None:
        def _panel_item(vid: str, artist: str, title: str, mvt: str, w: int, h: int) -> dict:
            return {
                "playlistPanelVideoRenderer": {
                    "videoId": vid,
                    "title": {"runs": [{"text": title}]},
                    "longBylineText": {"runs": [{"text": artist}]},
                    "lengthText": {"runs": [{"text": "2:40"}]},
                    "thumbnail": {"thumbnails": [{"url": f"https://img/{vid}.jpg", "width": w, "height": h}]},
                    "navigationEndpoint": {
                        "watchEndpoint": {
                            "watchEndpointMusicSupportedConfigs": {
                                "watchEndpointMusicConfig": {"musicVideoType": mvt}
                            }
                        }
                    },
                }
            }

        fake_next = {
            "contents": {
                "singleColumnMusicWatchNextResultsRenderer": {
                    "tabbedRenderer": {
                        "watchNextTabbedResultsRenderer": {
                            "tabs": [
                                {"tabRenderer": {"title": "Похожие", "endpoint": {"browseEndpoint": {"browseId": "MPLA_REL"}}}},
                            ]
                        }
                    },
                    "playlist": {
                        "contents": [
                            _panel_item("vid_atv1", "FRIENDLY THUG 52 NGG", "Sladki Snov Rapper 2", "MUSIC_VIDEO_TYPE_ATV", 544, 544),
                            _panel_item("vid_ugc1", "Glass Cage", "Xcho - Ты и Я", "MUSIC_VIDEO_TYPE_UGC", 853, 479),
                            _panel_item("vid_omv_bad", "SkywhyWalkerUk", "4n Way - Куда-нибудь", "MUSIC_VIDEO_TYPE_OMV", 853, 479),
                            _panel_item("vid_omv_good", "Big Baby Tape", "Turbo (Majestic)", "MUSIC_VIDEO_TYPE_OMV", 853, 479),
                            _panel_item("vid_intro", "V $ X V PRiNCE", "NOVЫЙ (Intro)", "MUSIC_VIDEO_TYPE_ATV", 544, 544),
                        ]
                    },
                }
            }
        }

        with (
            patch.object(catalog, "ytm_find_video_id", AsyncMock(return_value="seed_vid")),
            patch.object(catalog, "request_with_retry", AsyncMock(return_value=_FakeResp(fake_next))),
        ):
            res_std = await catalog.ytm_radio_with_context("Big Baby Tape", "Supersonic", mood="", atv_only=False)
            titles_std = [(t.artist, t.title) for t in res_std["tracks"]]
            self.assertEqual(
                titles_std,
                [
                    ("FRIENDLY THUG 52 NGG", "Sladki Snov Rapper 2"),
                    ("Big Baby Tape", "Turbo (Majestic)"),
                ],
            )

            res_atv = await catalog.ytm_radio_with_context("Big Baby Tape", "Supersonic", mood="chill", atv_only=True)
            titles_atv = [(t.artist, t.title) for t in res_atv["tracks"]]
            self.assertEqual(titles_atv, [("FRIENDLY THUG 52 NGG", "Sladki Snov Rapper 2")])

    async def test_deezer_artist_top_primary_only(self) -> None:
        dz_payload = {
            "data": [
                {"id": 1, "title": "СВАГА", "duration": 150, "artist": {"id": 999, "name": "HELLOVERCAVI"}, "album": {"title": "A"}},
                {"id": 2, "title": "Блэсс гад", "duration": 160, "artist": {"id": 50462772, "name": "SODA LUV"}, "album": {"title": "B"}},
                {"id": 3, "title": "На чиле", "duration": 190, "artist": {"id": 4278923, "name": "Джиган"}, "album": {"title": "C"}},
            ]
        }
        with patch.object(catalog.http_hub, "get_direct_first", AsyncMock(return_value=_FakeResp(dz_payload))):
            tracks = await catalog.deezer_artist_top("50462772", limit=5, primary_only=True)
            self.assertEqual([(t.artist, t.title) for t in tracks], [("SODA LUV", "Блэсс гад")])


class TestWaveEngineV7(unittest.TestCase):
    def test_select_wave_seeds_places_recent_like_in_top3_and_bans_poison(self) -> None:
        now = int(time.time())
        prof = recs.TasteProfile(user_id=1)
        prof.parsed_tracks = tuple(
            [
                (f"kizaru::t{i}", "kizaru", f"Track {i}", "", 1.5)
                for i in range(6)
            ]
            + [
                (f"magnum opus::m{i}", "Magnum Opus", f"Song {i}", "", 1.5)
                for i in range(6)
            ]
            + [
                (f"hugo loud::h{i}", "Hugo Loud", f"Cut {i}", "", 1.4)
                for i in range(6)
            ]
            + [
                (f"onehit::x{i}", f"OneHit{i}", "Random", "", 1.3)
                for i in range(200)
            ]
        )
        prof.parsed_artist_scores = {"kizaru": 30.0, "magnum opus": 28.0, "hugo loud": 25.0}
        prof.parsed_artist_counts.update({"kizaru": 6, "magnum opus": 6, "hugo loud": 6})
        prof.artist_scores = {"kizaru": 35.0, "magnum opus": 28.0, "hugo loud": 25.0, "yeschapskii": 10.0}
        prof.artist_positives.update({"kizaru": 6, "magnum opus": 6, "hugo loud": 6, "yeschapskii": 2})
        prof.liked_artist_counts.update({"kizaru": 3, "yeschapskii": 2})
        # Make Magnum Opus a poison seed (0L / 3D)
        prof.seed_neg["magnum opus"] = 3
        prof.seed_pos["magnum opus"] = 0
        prof.recent_likes = [("yeschapskii", "ПНМД", "", now - 3600)]

        seeds = recs._select_wave_seeds(prof, count=6)
        seed_artists_top3 = [matching.artist_key(a) for a, _ in seeds[:3]]
        seed_artists_all = [matching.artist_key(a) for a, _ in seeds]
        self.assertIn("yeschapskii", seed_artists_top3)
        self.assertNotIn("magnum opus", seed_artists_all)

    def test_oneoff_non_library_like_excluded_from_seeds(self) -> None:
        now = int(time.time())
        prof = recs.TasteProfile(user_id=1)
        prof.parsed_tracks = tuple(
            [(f"kizaru::t{i}", "kizaru", f"Track {i}", "", 1.5) for i in range(6)]
            + [(f"hugo loud::h{i}", "Hugo Loud", f"Cut {i}", "", 1.4) for i in range(6)]
            + [(f"big baby tape::b{i}", "Big Baby Tape", f"Hit {i}", "", 1.4) for i in range(6)]
        )
        prof.parsed_artist_scores = {"kizaru": 30.0, "hugo loud": 25.0, "big baby tape": 25.0}
        prof.parsed_artist_counts.update({"kizaru": 6, "hugo loud": 6, "big baby tape": 6})
        prof.artist_scores = {**prof.parsed_artist_scores, "usher": 5.0}
        prof.artist_positives.update({"kizaru": 6, "hugo loud": 6, "big baby tape": 6, "usher": 1})
        prof.liked_artist_counts.update({"usher": 1})
        prof.recent_likes = [("Usher", "Yeah!", "", now - 300)]

        seeds = recs._select_wave_seeds(prof, count=6)
        self.assertNotIn("usher", [matching.artist_key(a) for a, _ in seeds])

    def test_rescore_pool_penalizes_unverified_drift_and_prunes_poison_seed(self) -> None:
        prof = recs.TasteProfile(user_id=1)
        prof.artist_scores = {"kizaru": 40.0}
        prof.artist_positives.update({"kizaru": 5})
        prof.liked_artists = {"kizaru"}
        prof.liked_artist_counts.update({"kizaru": 3})
        prof.seed_neg["magnum opus"] = 3
        prof.seed_pos["magnum opus"] = 0

        aff = recs._AffinityModel(pos_neighbors={"alblak 52": 1.0}, neg_neighbors={}, tag_affinity={})
        pool = [
            {
                "v": recs.ALGO_VERSION,
                "fp": "poison::t1",
                "artist": "ELMAN",
                "title": "Чёрная любовь",
                "base_score": 1.32,
                "jitter": 0.0,
                "sources": ["ytm_radio"],
                "seed_artists": ["magnum opus"],
            },
            {
                "v": recs.ALGO_VERSION,
                "fp": "mood_only::t2",
                "artist": "Unknown ChillGuy",
                "title": "Random Pop",
                "base_score": 0.80,
                "jitter": 0.0,
                "sources": ["ytm_mood_radio"],
                "seed_artists": ["kizaru"],
            },
            {
                "v": recs.ALGO_VERSION,
                "fp": "kizaru::newtrack",
                "artist": "kizaru",
                "title": "New Trap Track",
                "base_score": 1.0,
                "jitter": 0.0,
                "sources": ["liked_artist_top"],
                "seed_artists": ["kizaru"],
            },
            {
                "v": recs.ALGO_VERSION,
                "fp": "alblak 52::fresh",
                "artist": "ALBLAK 52",
                "title": "Verified Neighbor",
                "base_score": 1.25,
                "jitter": 0.0,
                "sources": ["ytm_radio", "ytm_related"],
                "seed_artists": ["kizaru", "hugo loud"],
            },
        ]
        rescored = recs._rescore_pool(pool, prof, aff, {}, mode="balance", vibe="chill")
        fps = [x["fp"] for x in rescored]
        self.assertNotIn("poison::t1", fps)
        self.assertEqual(fps[0], "alblak 52::fresh")
        self.assertLess(fps.index("kizaru::newtrack"), fps.index("mood_only::t2"))


class TestWaveSessionV7(unittest.IsolatedAsyncioTestCase):
    async def test_replenish_wave_picks_and_dislike_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            await db.connect()
            try:
                uid = 42
                await db.upsert_user(uid, "tester", "Test")
                # Two dislikes after session updated_at should trigger pool rebuild
                now = int(time.time())
                await db.add_event(uid, "kizaru::ok", "kizaru", "Plug", "like")
                legacy_pool = [
                    {"v": 6, "fp": "kizaru::a", "artist": "kizaru", "title": "A", "score": 1.5, "base_score": 1.5, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]},
                    {"v": 6, "fp": "kizaru::b", "artist": "kizaru", "title": "B", "score": 1.4, "base_score": 1.4, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]},
                    {"v": 6, "fp": "alblak 52::c", "artist": "ALBLAK 52", "title": "C", "score": 1.3, "base_score": 1.3, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]},
                ]
                await db.save_wave_session(uid, "balance", "", "", legacy_pool, ["kizaru::a"])

                # Test replenish_wave_picks draws unshown item
                backups = await recs.replenish_wave_picks(db, uid, count=1)
                self.assertEqual(len(backups), 1)
                self.assertNotEqual(backups[0]["fp"], "kizaru::a")

                # Wait >0s or backdate session so dislikes are strictly newer than updated_at
                await db._conn.execute("UPDATE wave_sessions SET updated_at=? WHERE user_id=?", (now - 100, uid))
                await db._conn.commit()
                await db.add_event(uid, "bad1::x", "Bad1", "X", "dislike")
                await db.add_event(uid, "bad2::y", "Bad2", "Y", "dislike")

                fresh_mock = [
                    {"v": recs.ALGO_VERSION, "fp": "hugo loud::fresh", "artist": "Hugo Loud", "title": "Fresh", "score": 1.6, "base_score": 1.6, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]},
                ]
                with patch.object(recs, "_gather_candidates", AsyncMock(return_value=fresh_mock)):
                    picks, mode = await recs.next_wave_batch(db, uid, batch_size=5)
                self.assertEqual(mode, "balance")
                self.assertEqual([p["fp"] for p in picks], ["hugo loud::fresh"])
            finally:
                await db.close()

    async def test_ytm_coherence_gate_drops_zero_overlap_and_triggers_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_coh.sqlite3")
            await db.connect()
            try:
                uid = 77
                await db.upsert_user(uid, "tester", "Test")
                prof = recs.TasteProfile(user_id=uid)
                for i in range(30):
                    ak = f"rapper{i}"
                    prof.parsed_artist_counts[ak] = 3
                    prof.artist_scores[ak] = 10.0
                    prof.artist_positives[ak] = 3
                aff = recs._AffinityModel()

                bad_radio = {
                    "tracks": [
                        CatalogTrack(ref=f"ytm:bad{i}", artist=f"PopSinger{i}", title=f"Pop {i}", duration_s=180)
                        for i in range(8)
                    ],
                    "related_browse_id": "MPLA_BAD",
                }
                good_radio = {
                    "tracks": [
                        CatalogTrack(ref=f"ytm:ok{i}", artist=f"Rapper{i}", title=f"Trap {i}", duration_s=170)
                        for i in range(8)
                    ],
                    "related_browse_id": "MPLA_OK",
                }

                async def fake_ytm(artist: str, title: str, **kwargs):
                    if artist == "SparseSeed":
                        return bad_radio
                    return good_radio

                seeds = [
                    ("SparseSeed", "Song0"),
                    ("Rapper0", "Track0"),
                    ("Rapper1", "Track1"),
                    ("Rapper2", "Track2"),
                ]
                with (
                    patch.object(recs, "ytm_radio_with_context", side_effect=fake_ytm),
                    patch.object(recs, "ytm_related_tracks_and_artists", AsyncMock(return_value=([], []))),
                    patch.object(recs, "_ensure_artist_meta", AsyncMock(return_value={})),
                ):
                    pool = await recs._gather_candidates(db, seeds, ["Rapper0"], prof, aff, {}, mode="discovery")
                artists = {p["artist"] for p in pool}
                self.assertFalse(any(a.startswith("PopSinger") for a in artists))
                self.assertTrue(any(a.startswith("Rapper") for a in artists))
            finally:
                await db.close()


class TestWaveEngineV8(unittest.IsolatedAsyncioTestCase):
    async def test_wave_autoplay_event_does_not_bypass_one_dislike_ban(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v8_ban.sqlite3")
            await db.connect()
            try:
                uid = 101
                await db.upsert_user(uid, "u101", "U101")
                await db.create_playlist(
                    uid, "MyVK", "vk", "", [{"artist": "kizaru", "title": "Plug"}]
                )
                # Wave served PopStar -> app sent play_event at 0.0s -> user hit dislike
                await db.record_wave_rec_meta_bulk(uid, [("popstar::hit", ["ytm_radio"], ["lsp"])])
                await db.add_event(uid, "popstar::hit", "PopStar", "Hit", "play")
                await db.add_event(uid, "popstar::hit", "PopStar", "Hit", "dislike")

                prof = await recs.build_taste_profile(db, uid)
                self.assertEqual(prof.artist_positives["popstar"], 0)
                self.assertIn("popstar", prof.disliked_artists)
                self.assertTrue(prof.is_artist_blocked("PopStar"))
            finally:
                await db.close()

    async def test_session_dislikes_with_recent_like_runs_full_core_gather(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v8_hijack.sqlite3")
            await db.connect()
            try:
                uid = 102
                await db.upsert_user(uid, "u102", "U102")
                items = [{"artist": f"CoreArt{i}", "title": f"Track{j}"} for i in range(6) for j in range(6)]
                await db.create_playlist(uid, "MyVK", "vk", "", items)
                old_pool = [
                    {"v": recs.ALGO_VERSION, "fp": f"old::t{i}", "artist": f"Old{i}", "title": f"T{i}", "score": 1.2, "base_score": 1.2, "sources": ["ytm_radio"], "seed_artists": ["old"]}
                    for i in range(15)
                ]
                await db.save_wave_session(uid, "balance", "", "", old_pool, [])
                now = int(time.time())
                await db._conn.execute("UPDATE wave_sessions SET updated_at=? WHERE user_id=?", (now - 100, uid))
                await db._conn.commit()
                await db.add_event(uid, "lsp::belyi tanets", "ЛСП", "Белый танец", "like")
                await db.add_event(uid, "bad1::x", "Bad1", "X", "dislike")
                await db.add_event(uid, "bad2::y", "Bad2", "Y", "dislike")

                captured_light_flags: list[bool] = []
                captured_seeds_counts: list[int] = []

                async def fake_gather(*args, **kwargs):
                    captured_light_flags.append(bool(kwargs.get("light_boost_only", False)))
                    captured_seeds_counts.append(len(args[1]))
                    return [
                        {
                            "v": recs.ALGO_VERSION,
                            "fp": f"fresh{i}::t{i}",
                            "artist": f"FreshArt{i}",
                            "title": f"Title{i}",
                            "score": 1.5 - i * 0.02,
                            "base_score": 1.5 - i * 0.02,
                            "sources": ["ytm_radio"],
                            "seed_artists": [f"coreart{i % 3}"],
                        }
                        for i in range(10)
                    ]

                with patch.object(recs, "_gather_candidates", side_effect=fake_gather):
                    picks, _ = await recs.next_wave_batch(db, uid, batch_size=10)
                self.assertEqual(len(picks), 10)
                self.assertEqual(captured_light_flags, [False])
                self.assertGreaterEqual(captured_seeds_counts[0], 4)
            finally:
                await db.close()

    async def test_already_liked_and_favorites_excluded_from_balance_and_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v8_nolikes.sqlite3")
            await db.connect()
            try:
                uid = 103
                await db.upsert_user(uid, "u103", "U103")
                await db.create_playlist(uid, "❤️ Любимые", "favorites", "", [{"artist": "Kizaru", "title": "FavTrack"}])
                await db.create_playlist(
                    uid,
                    "VK",
                    "vk",
                    "",
                    [
                        {"artist": "Kizaru", "title": "FavTrack"},
                        {"artist": "Hugo Loud", "title": "ParsedUnliked"},
                    ],
                )
                await db.add_event(uid, "big baby tape::evliked", "Big Baby Tape", "EvLiked", "like")

                mixed_mock = [
                    {"v": recs.ALGO_VERSION, "fp": "kizaru::favtrack", "artist": "Kizaru", "title": "FavTrack", "score": 2.5, "base_score": 2.5, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]},
                    {"v": recs.ALGO_VERSION, "fp": "big baby tape::evliked", "artist": "Big Baby Tape", "title": "EvLiked", "score": 2.4, "base_score": 2.4, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]},
                    {"v": recs.ALGO_VERSION, "fp": "fresh::one", "artist": "Fresh1", "title": "One", "score": 1.4, "base_score": 1.4, "sources": ["ytm_radio"], "seed_artists": ["hugo loud"]},
                ]
                with patch.object(recs, "_gather_candidates", AsyncMock(return_value=mixed_mock)):
                    picks, _ = await recs.next_wave_batch(db, uid, mode="balance", batch_size=5)
                fps = [p["fp"] for p in picks]
                self.assertNotIn("kizaru::favtrack", fps)
                self.assertNotIn("big baby tape::evliked", fps)
                self.assertIn("fresh::one", fps)
            finally:
                await db.close()

    def test_pick_diverse_enforces_max_per_seed(self) -> None:
        prof = recs.TasteProfile(user_id=104)
        pool = (
            [
                {"v": recs.ALGO_VERSION, "fp": f"lsp{i}::t{i}", "artist": f"LspRel{i}", "title": f"T{i}", "score": 2.0 - i * 0.01, "sources": ["ytm_radio"], "seed_artists": ["lsp"]}
                for i in range(8)
            ]
            + [
                {"v": recs.ALGO_VERSION, "fp": f"kiz{i}::t{i}", "artist": f"KizRel{i}", "title": f"K{i}", "score": 1.5 - i * 0.01, "sources": ["ytm_radio"], "seed_artists": ["kizaru"]}
                for i in range(4)
            ]
            + [
                {"v": recs.ALGO_VERSION, "fp": f"hug{i}::t{i}", "artist": f"HugRel{i}", "title": f"H{i}", "score": 1.3 - i * 0.01, "sources": ["ytm_radio"], "seed_artists": ["hugo loud"]}
                for i in range(4)
            ]
        )
        picks = recs._pick_diverse(pool, count=10, shown_fps=set(), prof=prof, max_per_artist=1, familiar_target_ratio=0.1, max_per_seed=4)
        lsp_cnt = sum(1 for p in picks if p["seed_artists"] == ["lsp"])
        kiz_cnt = sum(1 for p in picks if p["seed_artists"] == ["kizaru"])
        hug_cnt = sum(1 for p in picks if p["seed_artists"] == ["hugo loud"])
        self.assertEqual(len(picks), 10)
        self.assertLessEqual(lsp_cnt, 4)
        self.assertGreaterEqual(kiz_cnt, 2)
        self.assertGreaterEqual(hug_cnt, 2)

    async def test_single_anchor_similar_does_not_inflate_pos_neighbors_or_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v8_single_anchor.sqlite3")
            await db.connect()
            try:
                uid = 105
                await db.upsert_user(uid, "u105", "U105")
                items = [{"artist": f"RapAnchor{i}", "title": f"Song{j}"} for i in range(12) for j in range(4)]
                await db.create_playlist(uid, "MyVK", "vk", "", items)
                # Two anchors share "VerifiedRapper"; only 1 anchor lists "PopOutlier" (and other anchors fill >=20 total neighbors)
                for i in range(10):
                    sims = ["VerifiedRapper"] + [f"ExtraSim{i}_{k}" for k in range(3)]
                    if i == 0:
                        sims.append("PopOutlier")
                    await db.save_artist_meta(
                        artist_key=f"rapanchor{i}",
                        display_name=f"RapAnchor{i}",
                        tags=["trap"],
                        similar=sims,
                        deezer_id=str(1000 + i),
                        has_lastfm=True,
                    )

                prof = await recs.build_taste_profile(db, uid)
                aff, meta_map = await recs._build_affinity_model(db, prof, allow_network=False)
                self.assertEqual(aff.pos_neighbor_support["popoutlier"], 1)
                self.assertGreaterEqual(aff.pos_neighbor_support["verifiedrapper"], 2)
                delta_pop = recs._score_candidate_affinity("PopOutlier", meta_map, aff, prof)
                delta_ver = recs._score_candidate_affinity("VerifiedRapper", meta_map, aff, prof)
                self.assertLessEqual(delta_pop, 0.12)
                self.assertGreater(delta_ver, delta_pop)
            finally:
                await db.close()


class TestWaveEngineV9(unittest.IsolatedAsyncioTestCase):
    async def test_search_and_manual_plays_do_not_affect_taste_or_wave(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v9_no_play.sqlite3")
            await db.connect()
            try:
                uid = 201
                await db.upsert_user(uid, "u201", "U201")
                await db.create_playlist(
                    uid,
                    "VK",
                    "vk",
                    "",
                    [{"artist": "kizaru", "title": f"Track {i}"} for i in range(6)],
                )
                for i in range(10):
                    await db.add_event(uid, f"vania dmitrienko::song{i}", "Ваня Дмитриенко", f"Song {i}", "play")

                prof = await recs.build_taste_profile(db, uid)
                self.assertEqual(prof.artist_scores.get("vania dmitrienko", 0.0), 0.0)
                self.assertEqual(prof.artist_positives.get("vania dmitrienko", 0), 0)
                self.assertNotIn("Ваня Дмитриенко", prof.top_artists(20))
                seeds = recs._select_wave_seeds(prof, count=6)
                self.assertNotIn("vania dmitrienko", [matching.artist_key(a) for a, _ in seeds])
            finally:
                await db.close()

    async def test_deezer_release_and_shared_playlists_do_not_pollute_taste(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v9_no_release_taste.sqlite3")
            await db.connect()
            try:
                uid = 202
                await db.upsert_user(uid, "u202", "U202")
                await db.create_playlist(uid, "VK", "vk", "", [{"artist": "kizaru", "title": "Plug"}])
                await db.create_playlist(
                    uid,
                    "Choppa — Batukeiro",
                    "deezer_release",
                    "",
                    [{"artist": "Choppa", "title": f"Batukeiro {i}"} for i in range(12)],
                )
                await db.create_playlist(
                    uid,
                    "Friend Mix",
                    "shared",
                    "",
                    [{"artist": "PopFriendArtist", "title": f"Pop {i}"} for i in range(10)],
                )

                prof = await recs.build_taste_profile(db, uid)
                self.assertEqual(prof.parsed_artist_scores.get("choppa", 0.0), 0.0)
                self.assertEqual(prof.parsed_artist_scores.get("popfriendartist", 0.0), 0.0)
                top = [matching.artist_key(a) for a in prof.top_artists(20)]
                self.assertIn("kizaru", top)
                self.assertNotIn("choppa", top)
                self.assertNotIn("popfriendartist", top)
            finally:
                await db.close()

    async def test_favorites_drive_primary_wave_seeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test_v9_fav_seeds.sqlite3")
            await db.connect()
            try:
                uid = 203
                await db.upsert_user(uid, "u203", "U203")
                vk_items = [
                    {"artist": f"VkLib{i}", "title": f"LibTrack {j}"}
                    for i in range(6)
                    for j in range(4)
                ]
                await db.create_playlist(uid, "VK", "vk", "", vk_items)

                fav_artists = ["FavArtA", "FavArtB", "FavArtC", "FavArtD", "FavArtE", "FavArtF"]
                fav_items = []
                for fa in fav_artists:
                    for j in range(3):
                        fav_items.append({"artist": fa, "title": f"FavSong {j}"})
                        await db.add_event(uid, matching.fingerprint(fa, f"FavSong {j}"), fa, f"FavSong {j}", "like")
                await db.create_playlist(uid, "❤️ Любимые", "favorites", "", fav_items)

                prof = await recs.build_taste_profile(db, uid)
                seeds = recs._select_wave_seeds(prof, count=6)
                fav_keys = {matching.artist_key(x) for x in fav_artists}
                in_top3 = sum(1 for a, _ in seeds[:3] if matching.artist_key(a) in fav_keys)
                in_all6 = sum(1 for a, _ in seeds[:6] if matching.artist_key(a) in fav_keys)
                self.assertGreaterEqual(in_top3, 2)
                self.assertGreaterEqual(in_all6, 4)
            finally:
                await db.close()


if __name__ == "__main__":
    unittest.main()
