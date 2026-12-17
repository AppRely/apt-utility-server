from rest_framework import serializers


class AiRequestSerializer(serializers.Serializer):
    message = serializers.CharField(allow_blank=False, trim_whitespace=True)
    project_id = serializers.IntegerField(required=False, allow_null=True)
