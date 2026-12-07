from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.test import APITestCase

from accounts.models import User
from base.tokens import AccountRefreshToken
from chamas.models import Membership
from chamas.services import GroupService

from .models import ContributionPlan


class ContributionPlanCreateTests(APITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        cls.owner = User.objects.create_user(
            username="owner", phone="+254712345678", is_email_verified=True
        )
        cls.treasurer = User.objects.create_user(
            username="treasurer", phone="+254712345679"
        )
        cls.member = User.objects.create_user(username="member", phone="+254712345680")
        cls.outsider = User.objects.create_user(
            username="outsider", phone="+254712345681"
        )
        cls.group = GroupService.create_group(
            user=cls.owner, name="Baraka", group_type="chama"
        )
        cls.other_group = GroupService.create_group(
            user=cls.outsider, name="Upendo", group_type="sacco"
        )
        for user, code in ((cls.treasurer, "treasurer"), (cls.member, "member")):
            Membership.objects.create(
                group=cls.group,
                user=user,
                role=cls.group.roles.get(code=code),
                member_number=cls.group.next_member_number(),
                status=Membership.Status.ACTIVE,
            )
        cls.url = reverse(
            "group-contribution-plan-create", kwargs={"group_id": cls.group.pk}
        )

    def setUp(self) -> None:
        self.payload = {
            "name": "Monthly savings",
            "description": "Regular member savings",
            "amount_type": "minimum_floor",
            "default_amount": "1000.00",
            "is_mandatory": True,
            "frequency": "monthly",
            "start_date": "2099-01-01",
        }

    def _post(self, **fields: object) -> Response:
        return self.client.post(self.url, self.payload | fields, format="json")

    def test_owner_creates_a_future_active_plan_with_a_calendar_due_day(self) -> None:
        access = AccountRefreshToken.for_user(self.owner).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        response = self._post(due_day_of_month=31)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["status"], "success")
        data = response.data["data"]
        plan = ContributionPlan.objects.get()
        self.assertEqual(data["id"], str(plan.pk))
        self.assertEqual(data["group_id"], str(self.group.pk))
        self.assertEqual(data["created_by"], str(self.owner.pk))
        self.assertEqual(data["currency"], "KES")
        self.assertEqual(data["default_amount"], "1000.00")
        self.assertEqual(plan.default_amount, Decimal("1000.00"))
        self.assertEqual(data["start_date"], "2099-01-01")
        self.assertTrue(data["is_active"])
        self.assertTrue(data["date_created"])
        self.assertTrue(data["updated_at"])
        self.assertIsNone(data["due_offset_days"])

        for year, expected_day in ((2099, 28), (2104, 29)):
            with self.subTest(year=year):
                self.assertEqual(
                    plan.recurring_due_date(date(year, 2, 1), date(year, 3, 1)),
                    date(year, 2, expected_day),
                )

    def test_calendar_rule_uses_the_first_due_day_on_or_after_cycle_start(self) -> None:
        self.client.force_authenticate(self.treasurer)
        response = self._post(frequency="quarterly", due_day_of_month=10)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        plan = ContributionPlan.objects.get()
        self.assertEqual(plan.created_by, self.treasurer)
        self.assertEqual(
            plan.recurring_due_date(date(2099, 1, 15), date(2099, 4, 15)),
            date(2099, 2, 10),
        )

    def test_creates_one_time_and_recurring_plans_with_defaults(self) -> None:
        self.client.force_authenticate(self.owner)
        once = self._post(
            frequency="once", amount_type="any", default_amount=None,
            is_mandatory=False, is_active=False,
        )
        self.assertEqual(once.status_code, status.HTTP_201_CREATED, once.data)
        self.assertEqual(once.data["data"]["due_date"], "2099-01-01")
        self.assertIsNone(once.data["data"]["due_offset_days"])
        self.assertFalse(once.data["data"]["is_mandatory"])
        self.assertFalse(once.data["data"]["is_active"])
        for frequency in ("weekly", "biweekly", "monthly", "quarterly"):
            with self.subTest(frequency=frequency):
                response = self._post(frequency=frequency, amount_type="fixed")
                self.assertEqual(
                    response.status_code, status.HTTP_201_CREATED, response.data
                )
                self.assertEqual(response.data["data"]["due_offset_days"], 0)

    def test_accepts_explicit_one_time_date_and_recurring_offset(self) -> None:
        self.client.force_authenticate(self.owner)
        once = self._post(
            frequency="once", due_date="2099-01-10", end_date="2099-01-10"
        )
        self.assertEqual(once.status_code, status.HTTP_201_CREATED, once.data)
        self.assertEqual(once.data["data"]["due_date"], "2099-01-10")
        response = self._post(due_offset_days=30)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        plan = ContributionPlan.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(
            plan.recurring_due_date(date(2099, 2, 1), date(2099, 3, 1)),
            date(2099, 2, 28),
        )

    def test_rejects_invalid_amounts(self) -> None:
        self.client.force_authenticate(self.owner)
        for amount_type, default_amount in (
            ("fixed", None), ("fixed", "-1.00"), ("minimum_floor", "0.00"),
            ("fixed", "1.234"), ("any", "5.00"),
        ):
            with self.subTest(amount_type=amount_type, default_amount=default_amount):
                response = self._post(amount_type=amount_type, default_amount=default_amount)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("default_amount", response.data["errors"])
        self.assertFalse(ContributionPlan.objects.exists())

    def test_rejects_invalid_dates_and_mixed_scheduling(self) -> None:
        self.client.force_authenticate(self.owner)
        for fields, error in (
            ({"frequency": "yearly"}, "frequency"),
            ({"start_date": "2099-02-30"}, "start_date"),
            ({"end_date": "2098-12-31"}, "end_date"),
            ({"frequency": "once", "due_offset_days": 0}, "due_offset_days"),
            ({"frequency": "once", "due_day_of_month": 1}, "due_day_of_month"),
            ({"frequency": "once", "due_date": "2098-12-31"}, "due_date"),
            (
                {"frequency": "once", "due_date": "2099-01-03", "end_date": "2099-01-02"},
                "due_date",
            ),
            ({"due_date": "2099-01-02"}, "due_date"),
            ({"frequency": "weekly", "due_day_of_month": 10}, "due_day_of_month"),
            ({"due_day_of_month": 32}, "due_day_of_month"),
            ({"due_day_of_month": 10, "due_offset_days": 0}, "due_offset_days"),
            ({"frequency": "weekly", "due_offset_days": 7}, "due_offset_days"),
            ({"frequency": "biweekly", "due_offset_days": 14}, "due_offset_days"),
        ):
            with self.subTest(fields=fields):
                response = self._post(**fields)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(error, response.data["errors"])
        self.assertFalse(ContributionPlan.objects.exists())

    def test_rejects_client_supplied_system_fields(self) -> None:
        self.client.force_authenticate(self.owner)
        protected = {
            "id": str(self.group.pk),
            "group_id": str(self.other_group.pk),
            "created_by": str(self.outsider.pk),
            "currency": "USD",
            "date_created": "2026-12-07T10:00:00Z",
            "updated_at": "2026-12-07T10:00:00Z",
        }
        response = self._post(**protected)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data["errors"]), set(protected))
        self.assertFalse(ContributionPlan.objects.exists())

    def test_permission_is_scoped_to_active_membership_in_the_requested_group(self) -> None:
        self.assertEqual(self._post().status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(self.member)
        self.assertEqual(self._post().status_code, status.HTTP_403_FORBIDDEN)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self._post().status_code, status.HTTP_404_NOT_FOUND)

        Membership.objects.filter(group=self.group, user=self.treasurer).update(
            status=Membership.Status.SUSPENDED
        )
        self.client.force_authenticate(self.treasurer)
        self.assertEqual(self._post().status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(ContributionPlan.objects.exists())

    def test_database_rejects_invalid_rules_outside_the_api(self) -> None:
        self.client.force_authenticate(self.owner)
        created = self._post(due_day_of_month=31)
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        plans = ContributionPlan.objects.filter(pk=created.data["data"]["id"])
        for update in (
            {"default_amount": None},
            {"end_date": date(2098, 12, 31)},
            {"due_offset_days": 0},
            {"due_day_of_month": None},
        ):
            with self.subTest(update=update), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    plans.update(**update)

    def _create(self, **fields: object) -> dict:
        self.client.force_authenticate(self.owner)
        response = self._post(**fields)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return response.data["data"]

    def _detail_url(self, plan_id: str, *, group_id: UUID | None = None) -> str:
        return reverse(
            "group-contribution-plan-detail",
            kwargs={"group_id": group_id or self.group.pk, "plan_id": plan_id},
        )

    def test_patch_updates_only_supplied_fields_and_can_deactivate(self) -> None:
        created = self._create(due_day_of_month=10)
        url = self._detail_url(created["id"])
        response = self.client.patch(
            url,
            {"name": "Revised savings", "default_amount": "1200.00", "is_active": False},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        plan = ContributionPlan.objects.get(pk=created["id"])
        self.assertEqual(plan.name, "Revised savings")
        self.assertEqual(plan.default_amount, Decimal("1200.00"))
        self.assertFalse(plan.is_active)
        self.assertTrue(plan.is_mandatory)
        self.assertEqual(plan.due_day_of_month, 10)
        self.assertEqual(response.data["data"]["date_created"], created["date_created"])
        updated_at = response.data["data"]["updated_at"]
        response = self.client.patch(url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["data"]["updated_at"], updated_at)

    def test_patch_validates_combined_amount_date_and_scheduling_rules(self) -> None:
        created = self._create(due_day_of_month=10, end_date="2099-02-01")
        url = self._detail_url(created["id"])
        for fields, error in (
            ({"amount_type": "any"}, "default_amount"),
            ({"frequency": "weekly"}, "due_day_of_month"),
            ({"due_offset_days": 2}, "due_offset_days"),
            ({"start_date": "2099-03-01"}, "end_date"),
        ):
            with self.subTest(fields=fields):
                response = self.client.patch(url, fields, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(error, response.data["errors"])
        plan = ContributionPlan.objects.get(pk=created["id"])
        self.assertEqual(plan.due_day_of_month, 10)
        self.assertEqual(plan.default_amount, Decimal("1000.00"))

        response = self.client.patch(
            url,
            {
                "amount_type": "any",
                "default_amount": None,
                "frequency": "once",
                "due_day_of_month": None,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["data"]["due_date"], created["start_date"])
        response = self.client.patch(
            url, {"frequency": "weekly", "due_date": None, "due_offset_days": 6},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["data"]["due_offset_days"], 6)

    def test_detail_and_patch_enforce_permissions_and_group_isolation(self) -> None:
        created = self._create()
        url = self._detail_url(created["id"])
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.patch(url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get(url).status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.patch(url).status_code, status.HTTP_403_FORBIDDEN)
        self.client.force_authenticate(self.outsider)
        foreign = self._detail_url(created["id"], group_id=self.other_group.pk)
        for response in (self.client.get(foreign), self.client.patch(foreign)):
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            self.assertEqual(response.data["message"], "Contribution plan not found.")
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)
        self.client.force_authenticate(self.owner)
        self.assertEqual(
            self.client.get(self._detail_url(str(uuid4()))).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        response = self.client.patch(
            url,
            {"group_id": str(self.other_group.pk), "updated_at": created["updated_at"]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data["errors"]), {"group_id", "updated_at"})

    def test_list_filters_search_order_and_pagination(self) -> None:
        alpha = self._create(name="Alpha Savings")
        self._create(name="Beta Project", frequency="once")
        self._create(name="Inactive Savings", is_active=False, is_mandatory=False)
        newest = self._create(name="Zeta Savings")
        other_url = reverse(
            "group-contribution-plan-create", kwargs={"group_id": self.other_group.pk}
        )
        self.client.force_authenticate(self.outsider)
        response = self.client.post(other_url, self.payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(self.client.get(self.url).status_code, status.HTTP_404_NOT_FOUND)

        self.client.force_authenticate(self.member)
        response = self.client.get(
            self.url,
            {
                "search": "SAVINGS", "is_active": "true", "is_mandatory": "true",
                "frequency": "monthly", "amount_type": "minimum_floor",
                "ordering": "name", "page_size": 1,
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        data = response.data["data"]
        self.assertEqual(data["count"], 2)
        self.assertTrue(data["pagination"]["has_next"])
        self.assertEqual([plan["id"] for plan in data["results"]], [alpha["id"]])
        unfiltered = self.client.get(self.url).data["data"]
        self.assertEqual(unfiltered["count"], 4)
        self.assertEqual(unfiltered["results"][0]["id"], newest["id"])
        inactive = self.client.get(
            self.url, {"is_active": "false", "is_mandatory": "false"}
        ).data["data"]
        self.assertEqual(
            [plan["name"] for plan in inactive["results"]], ["Inactive Savings"]
        )

    def test_list_rejects_invalid_query_values(self) -> None:
        self.client.force_authenticate(self.member)
        for filters in (
            {"ordering": "created_by"}, {"is_active": "maybe"},
            {"amount_type": "unknown"}, {"page_size": 0},
        ):
            with self.subTest(filters=filters):
                response = self.client.get(self.url, filters)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
