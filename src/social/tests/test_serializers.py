from src.social.serializers import SocialSerializer


class TestSocialSerializer:
    def test_rejects_blank_or_missing_access_token(self):
        assert SocialSerializer(data={}).is_valid() is False
        assert SocialSerializer(data={"access_token": "   "}).is_valid() is False

    def test_accepts_non_empty_access_token_and_trims_whitespace(self):
        serializer = SocialSerializer(data={"access_token": "  token-123  "})
        assert serializer.is_valid() is True
        assert serializer.validated_data["access_token"] == "token-123"
