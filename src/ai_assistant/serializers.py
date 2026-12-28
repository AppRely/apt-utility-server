from rest_framework import serializers


class AiRequestSerializer(serializers.Serializer):
    message = serializers.CharField(allow_blank=False, trim_whitespace=True)
    project_id = serializers.IntegerField(required=False, allow_null=True)
    conversation_id = serializers.CharField(required=False, allow_blank=False, trim_whitespace=True)
    client_id = serializers.UUIDField(required=True)


class ConversationSerializer(serializers.Serializer):
    client_id = serializers.UUIDField(required=True)
    title = serializers.CharField(required=False, allow_blank=False, max_length=200)


class ApiKeyConfigurationSerializer(serializers.Serializer):
    api_key = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        write_only=True,
        trim_whitespace=True,
    )
    model = serializers.CharField(required=False, allow_blank=False, trim_whitespace=True)

    def validate(self, attrs):
        api_key = (attrs.get("api_key") or "").strip()
        model = (attrs.get("model") or "").strip()
        if not api_key and not model:
            raise serializers.ValidationError("api_key or model is required.")
        attrs["api_key"] = api_key or None
        attrs["model"] = model or None
        return attrs


class ApiKeyModelsSerializer(serializers.Serializer):
    api_key = serializers.CharField(write_only=True, trim_whitespace=True)
