from rest_framework import serializers


class AiRequestSerializer(serializers.Serializer):
    message = serializers.CharField(allow_blank=False, trim_whitespace=True)
    project_id = serializers.IntegerField(required=False, allow_null=True)
    conversation_id = serializers.CharField(required=False, allow_blank=False, trim_whitespace=True)


class ApiKeyConfigurationSerializer(serializers.Serializer):
    api_key = serializers.CharField(required=False, write_only=True, trim_whitespace=True)
    model = serializers.CharField(required=False, allow_blank=False, trim_whitespace=True)

    def validate(self, attrs):
        if not attrs.get("api_key") and not attrs.get("model"):
            raise serializers.ValidationError("api_key or model is required.")
        return attrs


class ApiKeyModelsSerializer(serializers.Serializer):
    api_key = serializers.CharField(write_only=True, trim_whitespace=True)
