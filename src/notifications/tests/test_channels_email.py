import pytest
from django.template.exceptions import TemplateDoesNotExist

from src.notifications.channels.email import EmailChannel


class TestEmailChannel:
    subject = "subject line"
    to = "to@example.com"

    def test_raises_exception_when_template_does_not_exist(self):
        with pytest.raises(TemplateDoesNotExist):
            EmailChannel.send({}, "template_does_not_exist", self.subject, self.to)

    def test_sends_mail_with_valid_template(self):
        assert EmailChannel.send({}, "emails/user_reset_password.html", self.subject, self.to) == 1
