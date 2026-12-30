"""A password set by an administrator is temporary: the user must choose their
own at the next login before they can use the system."""

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from core.models import PasswordStatus

User = get_user_model()


class TemporaryPasswordTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("setup_eshraka", stdout=None)

    def setUp(self):
        translation.activate("en")
        self.addCleanup(translation.deactivate)
        # Created from the command line: not a temporary password.
        self.admin = User.objects.create_superuser("yusuf", password="Admin-pass-123")
        self.client.force_login(self.admin)

    def add_user_in_admin(self, username="ahmed", password="Temp-pass-2026"):
        response = self.client.post(reverse("admin:auth_user_add"), {
            "username": username, "password1": password, "password2": password, "usable_password": "true",
        })
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context.get("errors"))
        user = User.objects.get(username=username)
        self.assertTrue(user.is_staff)  # can sign in straight away
        return user

    def test_admin_created_superuser_is_not_forced(self):
        self.assertFalse(PasswordStatus.must_change_for(self.admin))
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

    def test_new_user_must_choose_password_then_can_work(self):
        user = self.add_user_in_admin()
        self.assertTrue(PasswordStatus.must_change_for(user))
        self.assertEqual(PasswordStatus.objects.get(user=user).set_by, self.admin)

        self.client.logout()
        self.assertTrue(self.client.login(username="ahmed", password="Temp-pass-2026"))
        response = self.client.get(reverse("admin:index"))
        self.assertRedirects(response, reverse("admin:password_change"), fetch_redirect_response=False)
        page = self.client.get(reverse("admin:password_change"))
        self.assertContains(page, "كلمة المرور الحالية مؤقتة")  # pages are Arabic by default
        # Language switch and logout still work while on a temporary password.
        self.assertNotEqual(self.client.post(reverse("set_language"), {"language": "ar", "next": "/admin/"})
                            .url, reverse("admin:password_change"))

        response = self.client.post(reverse("admin:password_change"), {
            "old_password": "Temp-pass-2026", "new_password1": "Ahmed-own-secret-77", "new_password2": "Ahmed-own-secret-77",
        })
        self.assertRedirects(response, reverse("admin:password_change_done"))
        self.assertFalse(PasswordStatus.must_change_for(user))
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

    def test_admin_resetting_a_password_makes_it_temporary_again(self):
        user = self.add_user_in_admin()
        PasswordStatus.objects.filter(user=user).update(must_change=False)
        response = self.client.post(reverse("admin:auth_user_password_change", args=[user.pk]), {
            "password1": "Reset-pass-2026", "password2": "Reset-pass-2026", "usable_password": "true",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(PasswordStatus.must_change_for(user))

    def test_temporary_password_message_in_arabic(self):
        with translation.override("ar"):
            self.assertEqual(
                translation.gettext("Your password is temporary. Please choose your own new password to continue."),
                "كلمة المرور الحالية مؤقتة. من فضلك اختر كلمة مرور جديدة خاصة بك للمتابعة.",
            )
