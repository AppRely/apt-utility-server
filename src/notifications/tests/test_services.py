from src.notifications import services as notification_services


class TestNotificationServices:
    def test_notify_dispatches_email_channel_for_registered_verb(self, monkeypatch):
        sent = []
        monkeypatch.setattr(
            notification_services.EmailChannel,
            "send",
            staticmethod(lambda **kwargs: sent.append(kwargs)),
        )
        notification_services.notify(
            notification_services.ACTIVITY_USER_RESETS_PASS,
            email_to=["user@example.com"],
            context={"reset_url": "https://example.com/reset"},
        )
        assert len(sent) == 1
        assert sent[0]["to"] == ["user@example.com"]
        assert sent[0]["subject"] == "Password Reset"

    def test_notify_ignores_unregistered_verb(self, monkeypatch):
        sent = []
        monkeypatch.setattr(
            notification_services.EmailChannel,
            "send",
            staticmethod(lambda **kwargs: sent.append(kwargs)),
        )
        notification_services.notify("unknown verb", email_to=["user@example.com"])
        assert sent == []
