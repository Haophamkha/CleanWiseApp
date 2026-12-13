import re

from rest_framework import serializers


def validate_business_code(value):
    value = value.strip().upper()
    if not 3 <= len(value) <= 50:
        raise serializers.ValidationError('Mã phải dài từ 3 đến 50 ký tự.')
    if not re.fullmatch(r'[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*', value):
        raise serializers.ValidationError(
            'Mã phải bắt đầu bằng chữ A–Z, chỉ gồm chữ không dấu, số và dấu _; '
            'không dùng dấu cách, hai dấu _ liên tiếp hoặc dấu _ ở cuối.'
        )
    return value
