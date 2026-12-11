from collections.abc import Mapping
from typing import Any

from rest_framework import serializers

from .models import (
    CALENDAR_FREQUENCIES,
    OFFSET_LIMITS,
    AmountType,
    ContributionPeriod,
    ContributionPlan,
    Frequency,
    MemberSubscription,
)


class ContributionPlanSerializer(serializers.ModelSerializer):
    group_id = serializers.UUIDField(read_only=True)
    created_by = serializers.UUIDField(source="created_by_id", read_only=True)
    currency = serializers.CharField(source="group.currency", read_only=True)
    is_mandatory = serializers.BooleanField()
    due_day_of_month = serializers.IntegerField(
        min_value=1, max_value=31, allow_null=True, required=False
    )
    due_offset_days = serializers.IntegerField(
        min_value=0, allow_null=True, required=False
    )

    class Meta:
        model = ContributionPlan
        fields = (
            "id",
            "group_id",
            "created_by",
            "name",
            "description",
            "amount_type",
            "default_amount",
            "currency",
            "is_mandatory",
            "frequency",
            "start_date",
            "end_date",
            "due_date",
            "due_day_of_month",
            "due_offset_days",
            "is_active",
            "allow_fixed_amount_overrides",
            "allow_member_cancellation",
            "date_created",
            "updated_at",
        )
        read_only_fields = ("id", "date_created", "updated_at")

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, Mapping):
            writable = {
                name for name, field in self.fields.items() if not field.read_only
            }
            unexpected = set(data) - writable
            if unexpected:
                raise serializers.ValidationError(
                    {field: "This field is not accepted." for field in sorted(unexpected)}
                )
        return super().to_internal_value(data)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        config = attrs
        if self.instance is not None:
            config = {
                field: getattr(self.instance, field)
                for field in (
                    "amount_type",
                    "default_amount",
                    "start_date",
                    "end_date",
                    "frequency",
                    "due_date",
                    "due_day_of_month",
                    "due_offset_days",
                )
            } | attrs

        amount = config.get("default_amount")
        if config["amount_type"] == AmountType.ANY:
            if amount is not None:
                raise serializers.ValidationError(
                    {"default_amount": "Leave this empty when any amount is allowed."}
                )
        elif amount is None or amount <= 0:
            raise serializers.ValidationError(
                {"default_amount": "Enter an amount greater than zero."}
            )

        start = config["start_date"]
        end = config.get("end_date")
        if end is not None and end < start:
            raise serializers.ValidationError(
                {"end_date": "The end date must be on or after the start date."}
            )

        frequency = config["frequency"]
        due_date = config.get("due_date")
        day = config.get("due_day_of_month")
        offset = config.get("due_offset_days")
        if frequency == Frequency.ONCE:
            if day is not None or offset is not None:
                raise serializers.ValidationError(
                    {
                        field: "This field is only used for recurring plans."
                        for field in ("due_day_of_month", "due_offset_days")
                        if config.get(field) is not None
                    }
                )
            if due_date is None:
                due_date = attrs["due_date"] = start
            if due_date < start or (end is not None and due_date > end):
                raise serializers.ValidationError(
                    {"due_date": "The due date must fall within the plan's dates."}
                )
        else:
            if due_date is not None:
                raise serializers.ValidationError(
                    {"due_date": "Use this field for one-time plans only."}
                )
            if day is not None:
                if frequency not in CALENDAR_FREQUENCIES:
                    raise serializers.ValidationError(
                        {
                            "due_day_of_month": "Use a calendar day for monthly or quarterly plans."
                        }
                    )
                if offset is not None:
                    raise serializers.ValidationError(
                        {"due_offset_days": "Choose either a calendar day or an offset."}
                    )
            else:
                limit = OFFSET_LIMITS[frequency]
                if offset is not None and offset > limit:
                    raise serializers.ValidationError(
                        {"due_offset_days": f"The offset must be at most {limit} days."}
                    )
                if offset is None:
                    attrs["due_offset_days"] = 0
        return attrs


class ContributionPlansQuerySerializer(serializers.Serializer):
    is_active = serializers.BooleanField(required=False)
    frequency = serializers.ChoiceField(choices=Frequency.choices, required=False)
    is_mandatory = serializers.BooleanField(required=False)
    amount_type = serializers.ChoiceField(choices=AmountType.choices, required=False)
    search = serializers.CharField(max_length=200, allow_blank=True, required=False)
    ordering = serializers.ChoiceField(
        choices=("date_created", "-date_created", "name", "-name"),
        default="-date_created",
    )


class ContributionPeriodCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.RegexField(
        r"\A[!-~]+\Z", max_length=128, trim_whitespace=False, required=False
    )


class PeriodPlanSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="plan_id")
    name = serializers.CharField(source="plan_name")


class ContributionPeriodSerializer(serializers.ModelSerializer):
    group_id = serializers.UUIDField(read_only=True)
    plan = PeriodPlanSerializer(source="*", read_only=True)
    created_at = serializers.DateTimeField(source="date_created", read_only=True)

    class Meta:
        model = ContributionPeriod
        fields = (
            "id",
            "group_id",
            "plan",
            "start_date",
            "end_date",
            "due_date",
            "frequency",
            "amount_type",
            "default_amount",
            "is_mandatory",
            "currency",
            "created_at",
        )
        read_only_fields = fields


class MemberSubscriptionSerializer(serializers.ModelSerializer):
    group_id = serializers.UUIDField()
    plan_id = serializers.UUIDField()
    membership_id = serializers.UUIDField()
    currency = serializers.CharField(source="group.currency")
    expected_amount = serializers.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        model = MemberSubscription
        fields = (
            "id", "group_id", "plan_id", "membership_id", "currency",
            "custom_expected_amount", "expected_amount", "status", "start_date",
            "end_date", "status_effective_date", "amount_effective_date",
            "date_created", "updated_at",
        )
        read_only_fields = fields


class MemberSubscriptionUpdateSerializer(serializers.Serializer):
    custom_expected_amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, allow_null=True
    )

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, Mapping):
            unexpected = set(data) - self.fields.keys()
            if unexpected:
                raise serializers.ValidationError(
                    {field: "This field is not accepted." for field in sorted(unexpected)}
                )
        return super().to_internal_value(data)


class MemberSubscriptionCreateSerializer(MemberSubscriptionUpdateSerializer):
    membership_id = serializers.UUIDField(required=False)
    custom_expected_amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, allow_null=True, required=False
    )
