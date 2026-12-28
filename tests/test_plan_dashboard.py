"""Multi-channel dashboard: rates, privacy, stream progress and writer merging."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from _loader import load

pd = load("plan_dashboard")


def event(request_id="r1", **overrides):
    base = {
        "session_id": "s1", "turn_id": "t1", "api_request_id": request_id,
        "api_call_count": 1, "model": "kimi-test", "provider": "custom",
        "base_url": "https://ark.cn-beijing.volces.com/api/plan/v3",
        "platform": "desktop", "started_at": 100.0, "ended_at": 105.0,
        "api_duration": 5.0, "first_chunk_at": 101.0,
        "usage": {
            "input_tokens": 1000, "output_tokens": 100, "cache_read_tokens": 4000,
            "cache_write_tokens": 250, "reasoning_tokens": 20,
        },
        "assistant_tool_call_count": 0, "finish_reason": "stop",
    }
    base.update(overrides)
    return base


class ChannelTests(unittest.TestCase):
    def test_public_plan_paths(self):
        self.assertEqual(pd.channel_for("https://ark.cn-beijing.volces.com/api/plan/v3"), "Agent Plan")
        self.assertEqual(pd.channel_for("https://ark.cn-beijing.volces.com/api/coding/v3"), "Coding Plan")

    def test_local_addresses_cover_loopback_private_and_container_hosts(self):
        for url in (
            "http://127.0.0.1:8000/v1", "http://localhost:11434/v1",
            "http://host.docker.internal:8000/v1", "http://192.168.1.20/v1",
            "http://10.0.0.2/v1", "http://172.20.0.2/v1", "http://gpu.local/v1",
        ):
            with self.subTest(url=url):
                self.assertEqual(pd.channel_for(url), "Local")

    def test_non_local_hosts_keep_their_identity(self):
        self.assertEqual(pd.channel_for("https://api.deepseek.com/v1"), "DeepSeek")
        self.assertEqual(pd.channel_for("https://open.bigmodel.cn/api/paas/v4"), "open.bigmodel.cn")
        self.assertEqual(pd.channel_for("", "custom"), "custom")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.store = pd.PlanDashboard(self.root, pid=101)

    def test_completed_call_has_confirmed_rates_and_usage_buckets(self):
        self.store.pre(event())
        self.store.post(event())
        result = self.store._merged()
        snap = pd.public_snapshot(result, now=105.0)
        route = snap["routes"][0]
        self.assertEqual(route["channel"], "Agent Plan")
        self.assertEqual(route["avg_decode_tps"], 25.0)
        self.assertEqual(route["avg_total_tps"], 20.0)
        self.assertEqual(route["median_ttft_s"], 1.0)
        self.assertEqual(route["cache_hit_pct"], 80.0)
        self.assertEqual(route["reasoning_pct"], 20.0)
        self.assertEqual((route["calls"], route["errors"]), (1, 0))
        self.assertEqual(snap["active_count"], 0)

    def test_short_burst_does_not_invent_a_decode_rate(self):
        item = event(ended_at=100.1, api_duration=0.1, first_chunk_at=100.05)
        self.store.pre(item)
        self.store.post(item)
        record = self.store._merged()["routes"]["Agent Plan|kimi-test"]["last"]
        self.assertIsNone(record["decode_tps"])
        self.assertAlmostEqual(record["stream_duration_s"], 0.05)
        self.assertAlmostEqual(record["total_tps"], 1000.0)

    def test_errors_count_but_never_enter_rate_denominators(self):
        bad = event("bad", error_type="rate_limit", status_code=429)
        self.store.pre(bad)
        self.store.error(bad)
        route = pd.public_snapshot(self.store._merged(), now=108.0)["routes"][0]
        self.assertEqual((route["calls"], route["errors"]), (1, 1))
        self.assertIsNone(route["avg_decode_tps"])
        self.assertIsNone(route["avg_total_tps"])
        self.assertTrue(route["last"]["error"])
        self.assertEqual(route["last"]["status_code"], 429)

    def test_stream_estimate_is_visible_and_text_is_never_persisted(self):
        secret = "PRIVATE-STREAM-MARKER-" + "x" * 80
        now = time.time()
        item = event(started_at=now, ended_at=now + 1)
        self.store.pre(item)
        self.store.stream({"session_id": "s1", "turn_id": "t1", "iteration": 1,
                           "model": "kimi-test", "delta": secret}, "delta")
        snap = pd.public_snapshot(self.store._merged(), now=time.time())
        self.assertEqual(snap["active_count"], 1)
        active = snap["routes"][0]["active"][0]
        self.assertGreater(active["live_tps_estimate"], 0)
        self.assertEqual(active["chars"], len(secret))
        disk = self.store.state_file.read_text(encoding="utf-8")
        self.assertNotIn(secret, disk)
        self.assertNotIn("PRIVATE-STREAM-MARKER", json.dumps(snap))
        self.store.post(item)
        self.assertEqual(pd.public_snapshot(self.store._merged())["active_count"], 0)

    def test_two_process_writers_merge_without_overwrite(self):
        first = self.store
        second = pd.PlanDashboard(self.root, pid=102)
        one = event("one")
        two = event("two", base_url="https://ark.cn-beijing.volces.com/api/coding/v3")
        for store, item in ((first, one), (second, two)):
            store.pre(item)
            store.post(item)
        merged = first._merged()
        snap = pd.public_snapshot(merged, now=106.0)
        self.assertEqual({r["channel"] for r in snap["routes"]}, {"Agent Plan", "Coding Plan"})
        self.assertEqual(merged["writers"], 2)

    def test_duplicate_request_history_and_active_rows_are_deduped(self):
        second = pd.PlanDashboard(self.root, pid=102)
        item = event("shared")
        for store in (self.store, second):
            store.pre(item)
        self.assertEqual(pd.public_snapshot(self.store._merged(), now=105.0)["active_count"], 1)
        for store in (self.store, second):
            store.post(item)
        snap = pd.public_snapshot(self.store._merged())
        self.assertEqual(snap["routes"][0]["calls"], 1)

    def test_stale_active_row_is_not_live_forever(self):
        self.store.pre(event(started_at=time.time() - 2000))
        self.assertEqual(pd.public_snapshot(self.store._merged())["active_count"], 0)


    def test_tokens_are_grouped_by_named_session_and_channel(self):
        titles = {
            "s1": {"session_id": "s1", "session_name": "Dashboard task", "session_channel": "desktop"},
            "s2": {"session_id": "s2", "session_name": "WeCom question", "session_channel": "wecom"},
        }
        store = pd.PlanDashboard(self.root, pid=103,
                                 session_resolver=lambda sid, platform: titles[sid])
        calls = [
            event("one", session_id="s1", turn_id="t1", api_call_count=1),
            event("two", session_id="s1", turn_id="t2", api_call_count=2),
            event("three", session_id="s2", turn_id="t3", api_call_count=3),
        ]
        for item in calls:
            store.pre(item)
            store.post(item)
        snap = pd.public_snapshot(store._merged(), now=106.0)
        route = snap["routes"][0]
        self.assertEqual(route["calls"], 3)
        self.assertEqual(route["session_count"], 2)
        sessions = {item["session_id"]: item for item in snap["sessions"]}
        self.assertEqual(sessions["s1"]["session_name"], "Dashboard task")
        self.assertEqual(sessions["s1"]["session_channel"], "desktop")
        self.assertEqual(sessions["s1"]["calls"], 2)
        self.assertEqual(sessions["s1"]["input_tokens"], 2000)
        self.assertEqual(sessions["s1"]["cache_read_tokens"], 8000)
        self.assertEqual(sessions["s1"]["output_tokens"], 200)
        self.assertEqual(sessions["s1"]["reasoning_tokens"], 40)
        self.assertEqual(sessions["s1"]["total_tokens"], 10200)
        self.assertEqual(sessions["s1"]["decode_tps"], 25.0)
        self.assertEqual(sessions["s1"]["total_tps"], 20.0)
        self.assertEqual(sessions["s1"]["median_ttft_s"], 1.0)
        self.assertEqual(sessions["s2"]["session_name"], "WeCom question")
        self.assertEqual(sessions["s2"]["session_channel"], "wecom")


class ModuleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        pd._reset_for_tests()

    def test_unconfigured_module_returns_an_empty_valid_snapshot(self):
        snap = pd.snapshot()
        self.assertEqual(snap["routes"], [])
        self.assertFalse(pd.status()["configured"])

    def test_configure_and_auxiliary_call(self):
        class State:
            data_dir = Path(self._tmp.name)

        class Ctx:
            state = State()

        pd.configure(Ctx())
        item = event(aux_task="title_generation")
        pd.on_pre_api(**item)
        pd.on_post_api(**item)
        snap = pd.snapshot()
        self.assertEqual(snap["routes"][0]["last"]["task"], "title_generation")
        self.assertTrue(pd.status()["configured"])
        self.assertTrue(pd.status()["enabled"])

    def test_plan_dashboard_disabled_via_config_pauses_collection(self):
        class State:
            data_dir = Path(self._tmp.name)

        class Ctx:
            state = State()
            enabled = False

            def get_config(self, key, default=None):
                if key == "plan_dashboard_enabled":
                    return self.enabled
                return default

        ctx = Ctx()
        pd.configure(ctx)
        self.assertFalse(pd.status()["enabled"])
        item = event()
        pd.on_pre_api(**item)
        pd.on_post_api(**item)
        self.assertEqual(pd.snapshot()["routes"], [])

    def test_stale_writer_files_compact_into_archive_without_losing_history(self):
        root = Path(self._tmp.name) / "plan-dashboard"
        root.mkdir(parents=True, exist_ok=True)
        old_ts = 1000.0
        for idx in range(5):
            pid = 9000 + idx
            w = pd.PlanDashboard(Path(self._tmp.name), pid=pid, session_resolver=lambda sid, p="": {
                "session_id": sid, "session_name": sid, "session_channel": p
            })
            ev = event(turn_id=f"turn-{idx}", api_request_id=f"req-{idx}", ended_at=1002.0 + idx)
            w.pre(ev)
            w.post(ev)
            payload = json.loads(w.state_file.read_text(encoding="utf-8"))
            payload["updated_at"] = old_ts
            w.state_file.write_text(json.dumps(payload), encoding="utf-8")

        live = pd.PlanDashboard(Path(self._tmp.name), pid=4242, session_resolver=lambda sid, p="": {
            "session_id": sid, "session_name": sid, "session_channel": p
        })
        snap = pd.public_snapshot(live._merged())
        self.assertEqual(snap["routes"][0]["calls"], 5)
        self.assertTrue(live.archive_file.exists())
        self.assertLessEqual(len(list(root.glob("state-*.json"))), 1)

    def test_active_only_route_is_visible_in_public_snapshot(self):
        store = pd.PlanDashboard(Path(self._tmp.name), pid=111)
        store.stream({"turn_id": "t1", "model": "live-only", "base_url": "https://api.example.com/v1"}, "start")
        store.stream({"turn_id": "t1", "delta": "hello"}, "delta")
        snap = pd.public_snapshot(store._merged())
        self.assertEqual(snap["active_count"], 1)
        self.assertEqual(len(snap["routes"]), 1)
        self.assertEqual(snap["routes"][0]["model"], "live-only")

    def test_session_metadata_infers_hermes_home_from_plugin_data_dir(self):
        import sqlite3
        home = Path(self._tmp.name) / "hermes-home"
        plugin_data = home / "plugin-data" / "perf-hud"
        plugin_data.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(home / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, display_name TEXT, source TEXT)")
        con.execute("INSERT INTO sessions VALUES ('sess-42', 'Test Session', '', 'desktop')")
        con.commit()
        con.close()
        pd._SESSION_CACHE.clear()
        store = pd.PlanDashboard(plugin_data, pid=777)
        meta = store._session_resolver("sess-42", "")
        self.assertEqual(meta["session_name"], "Test Session")
        self.assertEqual(meta["session_channel"], "desktop")

    def test_session_cache_is_bounded(self):
        pd._SESSION_CACHE.clear()
        for i in range(pd.MAX_SESSION_CACHE + 25):
            pd.session_metadata(f"bounded-sess-{i}", "cli")
        self.assertLessEqual(len(pd._SESSION_CACHE), pd.MAX_SESSION_CACHE)


class PrivacyAndIsolationTests(unittest.TestCase):
    """v1.1.2: credential-free provider URLs, per-profile collectors, deletion."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        pd._reset_for_tests()

    def _ctx(self, name):
        root = Path(self._tmp.name) / name
        root.mkdir(parents=True, exist_ok=True)

        class State:
            data_dir = root

        class Ctx:
            state = State()

        return Ctx(), root

    def test_base_url_credentials_are_stripped_everywhere(self):
        ctx, root = self._ctx("a")
        pd.configure(ctx)
        pd.on_pre_api(**event(base_url="https://user:pass@api.example.com/v1?api_key=***"))
        pd.on_post_api(**event(base_url="https://user:pass@api.example.com/v1?api_key=***"))
        snap = pd.snapshot()
        self.assertEqual(snap["routes"][0]["base_url"], "https://api.example.com/v1")
        blob = json.dumps(snap)
        self.assertNotIn("user:pass", blob)
        self.assertNotIn("sk-secret", blob)
        for path in (root / "plan-dashboard").glob("state-*.json"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("user:pass", text)
            self.assertNotIn("sk-secret", text)

    def test_two_profiles_keep_separate_folders_and_route_by_session(self):
        ctx_a, root_a = self._ctx("a")
        ctx_b, root_b = self._ctx("b")
        pd.configure(ctx_a)
        pd.configure(ctx_b)  # b is last configured
        pd.on_pre_api(**event(session_id="s-b"))
        pd.configure(ctx_a)  # a is last configured again
        pd.on_pre_api(**event(session_id="s-a"))
        # s-b is now known to profile b's writer; it must route back to b.
        pd.on_pre_api(**event(session_id="s-b"))
        blob_a = "".join(p.read_text(encoding="utf-8")
                         for p in (root_a / "plan-dashboard").glob("state-*.json"))
        blob_b = "".join(p.read_text(encoding="utf-8")
                         for p in (root_b / "plan-dashboard").glob("state-*.json"))
        self.assertIn("s-a", blob_a)
        self.assertNotIn("s-b", blob_a)
        self.assertIn("s-b", blob_b)
        self.assertNotIn("s-a", blob_b)

    def test_forget_sessions_everywhere_scrubs_all_writers(self):
        ctx, root = self._ctx("x")
        pd.configure(ctx)
        pd.on_pre_api(**event(session_id="keep", api_request_id="r-keep"))
        pd.on_post_api(**event(session_id="drop", api_request_id="r-drop"))
        folder = root / "plan-dashboard"
        self.assertTrue(list(folder.glob("state-*.json")))
        pd.forget_sessions_everywhere(root, "drop")
        blob = "".join(p.read_text(encoding="utf-8") for p in folder.glob("*.json"))
        self.assertNotIn("drop", blob)
        self.assertIn("keep", blob)

    def test_wipe_plan_dashboard_removes_the_folder(self):
        ctx, root = self._ctx("w")
        pd.configure(ctx)
        pd.on_pre_api(**event())
        self.assertTrue((root / "plan-dashboard").is_dir())
        pd.wipe_plan_dashboard(root)
        self.assertFalse((root / "plan-dashboard").exists())


class UrlSanitizationTests(unittest.TestCase):
    """v1.1.3: strict base-URL validation (userinfo, IPv6, malformed hosts)."""

    def test_schemeless_urls_get_http_and_lose_query(self):
        self.assertEqual(pd._sanitize_base_url("api.example.com/v1"), "http://api.example.com/v1")
        self.assertEqual(pd._sanitize_base_url("api.example.com/v1?key=sk-secret"),
                         "http://api.example.com/v1")

    def test_userinfo_is_rejected_when_scheme_less(self):
        self.assertEqual(pd._sanitize_base_url("user:pass@api.example.com/v1"), "")

    def test_userinfo_is_stripped_when_scheme_present(self):
        self.assertEqual(
            pd._sanitize_base_url("https://user:pass@api.example.com/v1?api_key=sk-secret"),
            "https://api.example.com/v1")

    def test_ipv6_hosts_keep_brackets_and_port(self):
        self.assertEqual(pd._sanitize_base_url("http://[::1]:9000/v1"), "http://[::1]:9000/v1")
        self.assertEqual(pd._sanitize_base_url("http://[2001:db8::1]/path"),
                         "http://[2001:db8::1]/path")

    def test_malformed_urls_are_rejected(self):
        for bad in ("http://[::1", "http://host:99999/v1", "ftp://files.example.com/x",
                    "not a url", "http:///v1", "http://-bad-.example.com/v1"):
            with self.subTest(url=bad):
                self.assertEqual(pd._sanitize_base_url(bad), "")

    def test_plain_hosts_and_ips_survive(self):
        self.assertEqual(pd._sanitize_base_url("http://127.0.0.1:8000/v1"),
                         "http://127.0.0.1:8000/v1")
        self.assertEqual(pd._sanitize_base_url("https://api.deepseek.com/v1"),
                         "https://api.deepseek.com/v1")


class TombstoneTests(unittest.TestCase):
    """Writes after delete/clear must not resurrect the deleted session."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        pd._reset_for_tests()

    def test_deleted_session_cannot_be_resurrected_by_late_writer(self):
        first = pd.PlanDashboard(self.root, pid=501)
        item = event(session_id="s-dead", api_request_id="r-dead")
        first.pre(item)
        first.post(item)
        pd.invalidate_loaded_state(self.root, session_id="s-dead")
        second = pd.PlanDashboard(self.root, pid=502)  # stale writer reloads
        second.pre(event(session_id="s-other", api_request_id="r-other"))
        second.pre(event(session_id="s-dead", api_request_id="r-dead-2"))
        second.post(event(session_id="s-dead", api_request_id="r-dead-3", ended_at=time.time()))
        blob = (self.root / "plan-dashboard" / "state-502.json").read_text(encoding="utf-8")
        self.assertIn("s-other", blob)
        self.assertNotIn("s-dead", blob)

    def test_wipe_tombstone_drops_old_records_keeps_new(self):
        old = pd.PlanDashboard(self.root, pid=601)
        stale = event(session_id="s-old", started_at=1000.0, ended_at=1001.0)
        old.pre(stale)
        old.post(stale)
        pd.invalidate_loaded_state(self.root)  # clear-history style wipe
        now = time.time()
        fresh = pd.PlanDashboard(self.root, pid=602)
        item = event(session_id="s-new", started_at=now, ended_at=now + 1)
        fresh.pre(item)
        fresh.post(item)
        blob = (self.root / "plan-dashboard" / "state-602.json").read_text(encoding="utf-8")
        self.assertIn("s-new", blob)
        self.assertNotIn("s-old", blob)


if __name__ == "__main__":
    unittest.main()
