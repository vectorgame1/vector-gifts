import asyncio
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import aiosqlite

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ai_client
from i18n import detect_language, LANGUAGES
from main import calculate_expression, split_telegram_text, settings_keyboard, main_keyboard, tools_keyboard, language_keyboard, store_keyboard, parse_plan_expiry, consume_request, refund_request, PLAN_LIMITS, STAR_PACKS, PENDING_TOOLS, clear_pending_tool


class CoreHelpersTests(unittest.TestCase):
    def test_only_russian_and_english_are_supported(self):
        self.assertEqual(set(LANGUAGES), {"ru", "en"})
        self.assertEqual(detect_language("en-US"), "en")
        self.assertEqual(detect_language("ru-RU"), "ru")
        self.assertEqual(detect_language("pl-PL"), "ru")
        self.assertEqual(detect_language(None), "ru")

    def test_ai_http_session_is_reused_and_can_be_closed(self):
        async def exercise():
            timeout = ai_client.aiohttp.ClientTimeout(total=3)
            async with ai_client.reusable_http_session(timeout):
                first = ai_client._shared_http_session
            async with ai_client.reusable_http_session(timeout):
                second = ai_client._shared_http_session
            self.assertIs(first, second)
            await ai_client.close_http_session()
            self.assertIsNone(ai_client._shared_http_session)
        asyncio.run(exercise())

    def test_chat_provider_accepts_tryflama_without_cloudflare(self):
        with patch.dict("os.environ", {"TRYFLAMA_API_KEY": "test-key", "CF_ACCOUNT_ID_2": "", "CF_API_TOKEN_2": ""}, clear=False):
            self.assertTrue(ai_client.is_chat_configured())
            self.assertFalse(ai_client.is_ai_configured("secondary"))

    def test_chat_provider_requires_a_configured_provider(self):
        with patch.dict("os.environ", {"TRYFLAMA_API_KEY": "", "CF_ACCOUNT_ID_2": "", "CF_API_TOKEN_2": ""}, clear=False):
            self.assertFalse(ai_client.is_chat_configured())

    def test_split_respects_message_limit(self):
        chunks = split_telegram_text(("word " * 80).strip(), limit=32)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(0 < len(chunk) <= 32 for chunk in chunks))

    def test_split_empty_answer(self):
        self.assertEqual(split_telegram_text("   "), [])

    def test_main_menu_uses_localized_labels_and_has_settings(self):
        import i18n
        for lang, labels in i18n.TEXTS.items():
            keyboard = main_keyboard(lang)
            buttons = [button.text for row in keyboard.keyboard for button in row]
            self.assertIn(labels["settings"], buttons)
            self.assertIn(labels["slides"], buttons)
            self.assertIn(labels["premium"], buttons)
            self.assertEqual(len(buttons), 14)
            self.assertIn(labels["store"], buttons)
            self.assertIn(labels["calculator"], buttons)
            self.assertIn(labels["translator"], buttons)
            plans = __import__("main").plans_keyboard(lang)
            back_button = plans.inline_keyboard[-1][0]
            self.assertTrue(back_button.text.startswith("⬅️"))

    def test_stars_store_and_study_tools_are_available(self):
        self.assertEqual(STAR_PACKS["credits_10"], {"credits": 10, "price": 10})
        self.assertEqual(STAR_PACKS["credits_150"], {"credits": 150, "price": 90})
        self.assertEqual(sum(len(row) for row in tools_keyboard("ru").inline_keyboard), 8)
        self.assertEqual(sum(len(row) for row in store_keyboard("en").inline_keyboard), 5)
        self.assertEqual(language_keyboard("ru").inline_keyboard[-1][0].text, "⬅️ Главное меню")

    def test_settings_keyboard_has_mode_language_and_clear_actions(self):
        keyboard = settings_keyboard("writer", "en")
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        callbacks = {button.callback_data for button in buttons}
        self.assertIn("settings:mode:chat", callbacks)
        self.assertIn("settings:mode:writer", callbacks)
        self.assertIn("menu:language", callbacks)
        self.assertIn("settings:clear", callbacks)
        self.assertIn("settings:style:concise", callbacks)
        self.assertIn("settings:style:balanced", callbacks)
        self.assertIn("settings:style:detailed", callbacks)
        self.assertIn("settings:profile", callbacks)
        self.assertIn("settings:home", callbacks)
        self.assertEqual(len(buttons), 9)
        writer_button = next(button for button in buttons if button.callback_data == "settings:mode:writer")
        self.assertTrue(writer_button.text.startswith("✅"))


    def test_pending_tool_is_cleared_when_context_changes(self):
        PENDING_TOOLS[909] = "quiz"
        clear_pending_tool(909)
        self.assertNotIn(909, PENDING_TOOLS)

    def test_calculator_handles_arithmetic(self):
        self.assertEqual(calculate_expression("2 * (3 + 4)"), "14")

    def test_calculator_rejects_code_and_invalid_math(self):
        self.assertIsNone(calculate_expression("__import__('os').system('echo nope')"))
        self.assertIsNone(calculate_expression("1 / 0"))


class SubscriptionTimeTests(unittest.TestCase):
    def test_naive_expiry_is_treated_as_utc(self):
        expiry = parse_plan_expiry("2030-01-02T03:04:05")
        self.assertIsNotNone(expiry)
        from datetime import timezone
        self.assertEqual(expiry.tzinfo, timezone.utc)

    def test_z_suffix_and_invalid_expiry(self):
        expiry = parse_plan_expiry("2030-01-02T03:04:05Z")
        self.assertEqual(expiry.utcoffset().total_seconds(), 0)
        self.assertIsNone(parse_plan_expiry("not-a-date"))
        self.assertIsNone(parse_plan_expiry(None))


class UsageConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "usage.sqlite3")
        import main
        self.main = main
        self.original_db_path = main.DB_PATH
        self.original_admin_ids = main.ADMIN_IDS
        main.DB_PATH = self.db_path
        main.ADMIN_IDS = set()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                CREATE TABLE users (
                    telegram_id INTEGER PRIMARY KEY,
                    plan TEXT NOT NULL DEFAULT 'free',
                    plan_expires_at TEXT,
                    daily_requests INTEGER NOT NULL DEFAULT 0,
                    usage_date TEXT,
                    bonus_requests INTEGER NOT NULL DEFAULT 0,
                    bonus_requests_used_today INTEGER NOT NULL DEFAULT 0
                )
            """)
            from datetime import datetime, timezone
            today = datetime.now(timezone.utc).date().isoformat()
            await db.execute(
                "INSERT INTO users (telegram_id, plan, daily_requests, usage_date) VALUES (?, 'free', ?, ?)",
                (303, PLAN_LIMITS["free"] - 1, today),
            )
            await db.commit()

    async def asyncTearDown(self):
        self.main.DB_PATH = self.original_db_path
        self.main.ADMIN_IDS = self.original_admin_ids
        self.temp_dir.cleanup()

    async def test_bonus_requests_are_used_after_daily_limit_and_refunded(self):
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).date().isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE users SET daily_requests=?, usage_date=?, bonus_requests=2 WHERE telegram_id=303",
                (PLAN_LIMITS["free"], today),
            )
            await db.commit()
        allowed, _, _, _ = await consume_request(303)
        self.assertTrue(allowed)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT bonus_requests, bonus_requests_used_today FROM users WHERE telegram_id=303")
            self.assertEqual(await cursor.fetchone(), (1, 1))
        await refund_request(303)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT bonus_requests, bonus_requests_used_today, daily_requests FROM users WHERE telegram_id=303")
            self.assertEqual(await cursor.fetchone(), (2, 0, PLAN_LIMITS["free"]))

    async def test_parallel_requests_cannot_exceed_daily_limit(self):
        results = await asyncio.gather(*(consume_request(303) for _ in range(12)))
        self.assertEqual(sum(1 for result in results if result[0]), 1)
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT daily_requests FROM users WHERE telegram_id=303")
            self.assertEqual((await cursor.fetchone())[0], PLAN_LIMITS["free"])


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "history.sqlite3")
        self.original_db_path = ai_client.DB_PATH
        ai_client.DB_PATH = self.db_path
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id INTEGER NOT NULL,
                    mode TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL
                )
                """
            )
            for index in range(12):
                await db.execute(
                    "INSERT INTO chat_history (telegram_id, mode, role, content) VALUES (?, ?, ?, ?)",
                    (101, "chat", "user" if index % 2 == 0 else "assistant", f"message-{index}"),
                )
            await db.execute(
                "INSERT INTO chat_history (telegram_id, mode, role, content) VALUES (?, ?, ?, ?)",
                (202, "chat", "user", "other-user-secret"),
            )
            await db.commit()

    async def asyncTearDown(self):
        ai_client.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    async def test_save_turn_keeps_only_four_recent_turns(self):
        for index in range(6):
            await ai_client._save_turn(101, "chat", f"user-{index}", f"assistant-{index}")
        history = await ai_client._load_history(101, "chat")
        self.assertEqual(len(history), 8)
        self.assertEqual(history[0]["content"], "user-2")
        self.assertEqual(history[-1]["content"], "assistant-5")

    async def test_clear_history_removes_all_modes_for_one_user_only(self):
        await ai_client._save_turn(101, "writer", "draft", "revision")
        await ai_client.clear_history(101)
        self.assertEqual(await ai_client._load_history(101, "chat"), [])
        self.assertEqual(await ai_client._load_history(101, "writer"), [])
        self.assertEqual(
            await ai_client._load_history(202, "chat"),
            [{"role": "user", "content": "other-user-secret"}],
        )

    async def test_history_is_limited_and_isolated_by_user_and_mode(self):
        history = await ai_client._load_history(101, "chat")
        self.assertEqual(len(history), 8)
        self.assertEqual(history[0]["content"], "message-4")
        self.assertEqual(history[-1]["content"], "message-11")
        self.assertNotIn("other-user-secret", str(history))
        self.assertEqual(await ai_client._load_history(101, "writer"), [])


if __name__ == "__main__":
    unittest.main()
