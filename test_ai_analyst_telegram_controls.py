import unittest
from types import SimpleNamespace
from ai_analyst.telegram_controls import _format_shadow_report, _is_authorized


class AIModeTelegramAuthorizationTests(unittest.TestCase):
    def test_only_configured_owner_in_private_chat_is_authorized(self):
        allowed = SimpleNamespace(
            effective_user=SimpleNamespace(id=123),
            effective_chat=SimpleNamespace(type="private"),
        )
        self.assertTrue(_is_authorized(allowed, 123))

    def test_other_user_is_rejected(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=456),
            effective_chat=SimpleNamespace(type="private"),
        )
        self.assertFalse(_is_authorized(update, 123))

    def test_group_chat_is_rejected_even_for_owner(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123),
            effective_chat=SimpleNamespace(type="group"),
        )
        self.assertFalse(_is_authorized(update, 123))


class AIShadowTelegramReportTests(unittest.TestCase):
    def test_blocked_shadow_report_explains_why_ai_did_not_run(self):
        report = _format_shadow_report({
            "status": "SHADOW_BLOCKED",
            "direction": "WAIT",
            "reason": "SESSION_CALENDAR_NOT_VERIFIED",
            "deterministic_signal": "BUY",
        }, "SHADOW")
        self.assertIn("قرار المحرك الفني: BUY", report)
        self.assertIn("لم يُنفذ تحليل AI", report)
        self.assertIn("لا ينفذ صفقات", report)

    def test_ai_decision_details_are_shown_without_inventing_price_levels(self):
        report = _format_shadow_report({
            "status": "ANALYST_PROPOSAL_ONLY",
            "direction": "SELL",
            "deterministic_signal": "BUY",
            "decision": {
                "direction": "SELL",
                "confidence": 72,
                "market_bias": "BEARISH",
                "setup_name": "liquidity_reversal",
                "timeframe_alignment": "PARTIAL",
                "rationale": "اختبار",
                "evidence": ["رفض مقاومة"],
                "risks": ["تعارض إطار"],
                "missing_data": [],
            },
        }, "SHADOW")
        self.assertIn("قرار AI: SELL", report)
        self.assertIn("قرار المحرك الفني: BUY", report)
        self.assertIn("الثقة الوصفية: 72%", report)
        self.assertIn("مستويات دخول/وقف/أهداف AI: غير متاحة", report)



if __name__ == "__main__":
    unittest.main()
