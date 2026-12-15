from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

VIEWS = "app_documents.views"


@override_settings(GAPO_API_URL="", GAPO_BOT_API_KEY="", GAPO_BOT_ID="")
class PasswordResetByEmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("vh_test", "vh_test@f88.vn", "Mat-khau-cu-123")

    def _request_reset(self):
        return self.client.post(reverse("password_reset"), {"username": "vh_test", "email": "vh_test@f88.vn"})

    @patch(f"{VIEWS}.send_graph_message")
    def test_sends_html_link_without_saving_to_sent_items(self, send):
        response = self._request_reset()

        self.assertRedirects(response, reverse("password_reset_done"))
        payload = send.call_args.args[0]
        self.assertEqual(payload["to"], ["vh_test@f88.vn"])
        self.assertEqual(payload["body"]["content_type"], "html")
        self.assertIn("http://testserver/accounts/reset/", payload["body"]["content"])
        self.assertFalse(send.call_args.kwargs["save_to_sent"])

    @patch(f"{VIEWS}.send_graph_message", side_effect=RuntimeError("graph down"))
    def test_shows_error_when_every_channel_fails(self, send):
        response = self._request_reset()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Không gửi được liên kết")
