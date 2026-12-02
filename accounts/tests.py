from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.response import Response
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from base.otp import OTPService
from base.tokens import AccountRefreshToken

from .models import OTPChallenge, User
from .ratelimit import LoginAccountThrottle, LoginThrottle, RegistrationThrottle
from .services import AccountService
from .views import LOGIN_OTP_COOKIE


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class RegistrationTests(APITestCase):
    def setUp(self) -> None:
        cache.clear()
        self.addCleanup(cache.clear)
        self.url = reverse("user-register")
        self.payload = {
            "first_name": "  Alice  ",
            "last_name": "  Kamau ",
            "email": " Alice@Example.COM ",
            "phone_number": "+376 312 345",
            "password": " A-strong-Password42! ",
            "password_confirmation": " A-strong-Password42! ",
        }

    def test_registration_creates_an_unverified_account(self) -> None:
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        user = User.objects.get(email="alice@example.com")
        self.assertEqual(
            parse_datetime(response.data["data"]["date_created"]), user.date_created
        )
        self.assertEqual((user.first_name, user.last_name), ("Alice", "Kamau"))
        self.assertEqual(user.phone, "+376312345")
        self.assertNotEqual(user.password, self.payload["password"])
        self.assertTrue(user.check_password(self.payload["password"]))
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_email_verified or user.is_phone_verified)
        self.assertFalse(user.is_staff or user.is_superuser or user.is_platform_admin)
        self.assertNotIn("password", response.data["data"])
        self.assertNotIn("password_confirmation", response.data["data"])

    def test_inactive_account_still_reserves_email(self) -> None:
        User.objects.create_user(
            username="inactive",
            email="alice@example.com",
            phone="+254712345678",
            is_active=False,
        )
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data["errors"])
        self.assertEqual(User.objects.count(), 1)

    def test_duplicate_phone_in_a_different_format_is_rejected(self) -> None:
        User.objects.create_user(
            username="existing",
            email="other@example.com",
            phone="+376312345",
        )
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("phone_number", response.data["errors"])

    def test_invalid_fields_and_password_policy(self) -> None:
        response = self.client.post(
            self.url,
            {
                **self.payload,
                "first_name": "  ",
                "last_name": "a" * 151,
                "email": "invalid",
                "phone_number": "0712345678",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            set(response.data["errors"]),
            {"first_name", "last_name", "email", "phone_number"},
        )

        response = self.client.post(
            self.url,
            {
                **self.payload,
                "password_confirmation": "different",
            },
            format="json",
        )
        self.assertIn("password_confirmation", response.data["errors"])

        response = self.client.post(
            self.url,
            {
                **self.payload,
                "password": "12345678",
                "password_confirmation": "12345678",
            },
            format="json",
        )
        self.assertIn("password", response.data["errors"])
        self.assertFalse(User.objects.exists())

    def test_backend_controlled_fields_are_rejected(self) -> None:
        backend_fields = {
            "is_staff": True,
            "is_superuser": True,
            "is_active": False,
            "is_platform_admin": True,
            "is_email_verified": True,
            "role": "Owner",
        }
        response = self.client.post(
            self.url, {**self.payload, **backend_fields}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data["errors"]), set(backend_fields))
        self.assertFalse(User.objects.exists())

    @override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": None})
    def test_rate_limits_failed_attempts_even_if_forwarded_header_changes(self) -> None:
        with (
            patch.object(RegistrationThrottle, "get_rate", return_value="2/hour"),
            patch.object(RegistrationThrottle, "timer", return_value=4000),
        ):
            for address in ("198.51.100.1", "198.51.100.2"):
                response = self.client.post(
                    self.url, {}, format="json", HTTP_X_FORWARDED_FOR=address
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            response = self.client.post(
                self.url,
                {},
                format="json",
                HTTP_X_FORWARDED_FOR="198.51.100.3",
            )
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertGreater(int(response["Retry-After"]), 0)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class LoginTests(APITestCase):
    def setUp(self) -> None:
        cache.clear()
        self.addCleanup(cache.clear)
        self.url = reverse("user-login")
        self.token_url = reverse("token_obtain_pair")
        self.password = " A-strong-Password42! "
        self.user = User.objects.create_user(
            username="evans",
            first_name="Evans",
            last_name="Kiprotich",
            email="evans@example.com",
            phone="+254712345678",
            password=self.password,
            is_email_verified=True,
        )

    def test_email_login_returns_tokens_and_public_user_fields(self) -> None:
        response = self.client.post(
            self.url,
            {
                "email": " EVANS@EXAMPLE.COM ",
                "password": self.password,
                "first_name": "Client-supplied name",
                "email_verified": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(set(response.data), {"access", "refresh", "user"})
        self.assertEqual(
            response.data["user"],
            {
                "id": str(self.user.pk),
                "first_name": "Evans",
                "last_name": "Kiprotich",
                "email": "evans@example.com",
                "email_verified": True,
            },
        )
        self.assertEqual(
            AccessToken(response.data["access"])["user_id"], str(self.user.pk)
        )
        self.assertEqual(
            RefreshToken(response.data["refresh"])["user_id"], str(self.user.pk)
        )
        self.assertIn("no-store", response["Cache-Control"])

    def _start_otp_login(self) -> tuple[str, str]:
        self.user.is_email_verified = False
        self.user.save(update_fields=["is_email_verified"])
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.url, {"email": self.user.email, "password": self.password}, format="json"
            )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED, response.data)
        self.assertEqual(response.data["data"], {})
        self.assertIn("no-store", response["Cache-Control"])
        cookie = response.cookies[LOGIN_OTP_COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual(cookie["path"], reverse("login-verify-otp"))
        self.assertEqual(int(cookie["max-age"]), OTPService.lifetime.total_seconds())
        self.assertEqual(mail.outbox[-1].to, [self.user.email])
        code = mail.outbox[-1].body.split(" code is ", 1)[1].split(".", 1)[0]
        return cookie.value, code

    def _submit_login_otp(self, otp: str) -> Response:
        return self.client.post(
            reverse("login-verify-otp"),
            {"otp": otp},
            format="json",
        )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_one_otp_verifies_email_and_completes_login(self) -> None:
        challenge, code = self._start_otp_login()
        with self.captureOnCommitCallbacks(execute=True):
            legacy = self.client.post(
                self.token_url,
                {"username": self.user.username, "password": self.password},
                format="json",
            )
        self.assertEqual(legacy.status_code, status.HTTP_202_ACCEPTED, legacy.data)
        self.assertEqual(legacy.data["data"], {})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(LOGIN_OTP_COOKIE, legacy.cookies)

        wrong_code = "000000" if code != "000000" else "000001"
        denied = self._submit_login_otp(wrong_code)
        self.assertEqual(denied.status_code, status.HTTP_400_BAD_REQUEST, denied.data)
        self.client.cookies.pop(LOGIN_OTP_COOKIE)
        self.assertEqual(self._submit_login_otp(code).status_code, status.HTTP_400_BAD_REQUEST)
        self.client.cookies[LOGIN_OTP_COOKIE] = challenge + "x"
        self.assertEqual(self._submit_login_otp(code).status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_email_verified)

        self.client.cookies[LOGIN_OTP_COOKIE] = challenge
        response = self._submit_login_otp(code)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(AccessToken(response.data["access"])["user_id"], str(self.user.pk))
        self.assertEqual(RefreshToken(response.data["refresh"])["user_id"], str(self.user.pk))
        self.assertTrue(response.data["user"]["email_verified"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response.cookies[LOGIN_OTP_COOKIE]["max-age"], 0)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_email_verified)
        self.client.cookies[LOGIN_OTP_COOKIE] = challenge
        replay = self._submit_login_otp(code)
        self.assertEqual(replay.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_login_challenge_rejects_expired_otp_and_replaced_code(self) -> None:
        challenge, code = self._start_otp_login()
        expires_at = OTPChallenge.objects.get(
            user=self.user, purpose=AccountService.login_email_purpose
        ).expires_at
        with patch.object(timezone, "now", return_value=expires_at + timedelta(seconds=1)):
            self.assertEqual(
                self._submit_login_otp(code).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            new_challenge, new_code = self._start_otp_login()
            self.client.cookies[LOGIN_OTP_COOKIE] = challenge
            self.assertEqual(
                self._submit_login_otp(new_code).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.client.cookies[LOGIN_OTP_COOKIE] = new_challenge
            self.assertEqual(
                self._submit_login_otp(new_code).status_code,
                status.HTTP_200_OK,
            )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_login_challenge_stops_accepting_codes_after_max_attempts(self) -> None:
        _, code = self._start_otp_login()
        wrong_code = "000000" if code != "000000" else "000001"
        for _ in range(OTPService.max_attempts):
            self.assertEqual(
                self._submit_login_otp(wrong_code).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
        self.assertEqual(
            self._submit_login_otp(code).status_code, status.HTTP_400_BAD_REQUEST
        )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_change_invalidates_the_login_challenge(self) -> None:
        _, code = self._start_otp_login()
        AccountService.change_password(
            self.user, current_password=self.password, new_password="Winter!River82Oak"
        )
        self.assertEqual(
            self._submit_login_otp(code).status_code, status.HTTP_400_BAD_REQUEST
        )

    def test_login_requires_email_and_password(self) -> None:
        response = self.client.post(
            self.url,
            {
                "username": self.user.username,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(set(response.data["errors"]), {"email", "password"})

        response = self.client.post(
            self.url,
            {
                "email": "invalid",
                "password": self.password,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data["errors"])

    def test_credential_failures_have_the_same_response(self) -> None:
        unknown = self.client.post(
            self.url,
            {
                "email": "missing@example.com",
                "password": self.password,
            },
            format="json",
        )
        wrong_password = self.client.post(
            self.url,
            {
                "email": self.user.email,
                "password": self.password.strip(),
            },
            format="json",
        )
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        inactive = self.client.post(
            self.url,
            {
                "email": self.user.email,
                "password": self.password,
            },
            format="json",
        )
        legacy = self.client.post(
            self.token_url,
            {
                "username": self.user.username,
                "password": self.password,
            },
            format="json",
        )
        for response in (unknown, wrong_password, inactive, legacy):
            self.assertEqual(
                response.status_code, status.HTTP_401_UNAUTHORIZED, response.data
            )
            self.assertEqual(response.data, unknown.data)
            self.assertEqual(response.data["message"], "Invalid email or password.")
            self.assertIn("WWW-Authenticate", response)

    def test_disabled_account_cannot_refresh(self) -> None:
        login = self.client.post(
            self.url,
            {
                "email": self.user.email,
                "password": self.password,
            },
            format="json",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK, login.data)
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        refresh = self.client.post(
            reverse("token_refresh"),
            {
                "refresh": login.data["refresh"],
            },
            format="json",
        )
        self.assertEqual(refresh.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertNotIn("access", refresh.data)

    def test_legacy_token_login_keeps_its_response_shape(self) -> None:
        response = self.client.post(
            self.token_url,
            {
                "username": self.user.username,
                "password": self.password,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(set(response.data), {"access", "refresh"})
        self.assertIn("no-store", response["Cache-Control"])

    def test_ip_limit_is_shared_between_login_routes(self) -> None:
        with (
            patch.object(LoginThrottle, "get_rate", return_value="2/min"),
            patch.object(LoginThrottle, "timer", return_value=4000),
        ):
            for url in (self.url, self.token_url):
                response = self.client.post(url, {}, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertGreater(int(response["Retry-After"]), 0)

    def test_account_limit_is_shared_by_email_username_and_ip(self) -> None:
        with (
            patch.object(LoginAccountThrottle, "get_rate", return_value="2/min"),
            patch.object(LoginAccountThrottle, "timer", return_value=4000),
        ):
            email_attempt = self.client.post(
                self.url,
                {
                    "email": "EVANS@example.com",
                    "password": "wrong",
                },
                format="json",
                REMOTE_ADDR="198.51.100.1",
            )
            username_attempt = self.client.post(
                self.token_url,
                {
                    "username": self.user.username,
                    "password": "wrong",
                },
                format="json",
                REMOTE_ADDR="198.51.100.2",
            )
            throttled = self.client.post(
                self.url,
                {
                    "email": self.user.email,
                    "password": self.password,
                },
                format="json",
                REMOTE_ADDR="198.51.100.3",
            )
        self.assertEqual(email_attempt.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(username_attempt.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(throttled.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertGreater(int(throttled["Retry-After"]), 0)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class VerifyEmailTests(APITestCase):
    def setUp(self) -> None:
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user(
            username="unverified", email="verify@example.com", phone="+254712345678",
        )
        self.url = reverse("email-verify")

    def _authenticate(self) -> None:
        access = AccountRefreshToken.for_user(self.user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

    def test_requires_authentication_and_uses_the_account_email(self) -> None:
        self.assertEqual(
            self.client.post(self.url, {}, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self._authenticate()
        response = self.client.post(self.url, {"email": "other@example.com"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data["errors"])
        self.assertEqual(len(mail.outbox), 0)

    def test_verifies_existing_email_with_a_single_use_otp(self) -> None:
        self._authenticate()
        with (
            patch("base.otp.secrets.randbelow", return_value=42),
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(self.url, {}, format="json")
            repeated = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED, response.data)
        self.assertEqual(repeated.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])

        wrong = self.client.post(self.url, {"otp": "000001"}, format="json")
        self.assertEqual(wrong.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_email_verified)

        verified = self.client.post(self.url, {"otp": "000042"}, format="json")
        self.assertEqual(verified.status_code, status.HTTP_200_OK, verified.data)
        self.assertTrue(verified.data["data"]["is_email_verified"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "verify@example.com")
        self.assertTrue(self.user.is_email_verified)
        self.assertEqual(self.client.get(reverse("account-me")).status_code, status.HTTP_200_OK)
        replayed = self.client.post(self.url, {"otp": "000042"}, format="json")
        self.assertEqual(replayed.status_code, status.HTTP_400_BAD_REQUEST)
