
from django.contrib.auth import get_user_model, authenticate
from django.test import TestCase
from django.urls import reverse

User = get_user_model()

PASSWORD = "StrongTestPassword123!"


class DeleteAccountBaseTest(TestCase):
    def setUp(self):
        # Create an administrator.
        self.admin = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password=PASSWORD
        )

        # Create an account that will be deactivated.
        self.target_user = User.objects.create_user(
            username="student",
            email="student@example.com",
            password=PASSWORD,
            role=User.Role.STUDENT
        )

        # Log in as administrator.
        self.client.force_login(self.admin)

        # Assumes the URL is named delete_account
        # and accepts the account's primary key.
        self.url = reverse(
            "delete_account",
            args=[self.target_user.pk]
        )


class SuccessfulAccountDeletionTests(DeleteAccountBaseTest):

    def test_admin_can_open_delete_confirmation_page(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

    def test_admin_can_deactivate_account(self):
        response = self.client.post(
            self.url,
            {"confirm_delete": "yes"}
        )

        self.target_user.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.target_user.is_active)

    def test_deactivated_account_remains_in_database(self):
        self.client.post(
            self.url,
            {"confirm_delete": "yes"}
        )

        self.assertTrue(
            User.objects.filter(pk=self.target_user.pk).exists()
        )

    def test_deactivated_account_cannot_log_in(self):
        self.client.post(
            self.url,
            {"confirm_delete": "yes"}
        )

        self.target_user.refresh_from_db()

        self.assertFalse(self.target_user.is_active)

        authenticated_user = authenticate(
            username="student",
            password=PASSWORD
        )

        self.assertIsNone(authenticated_user)


class CancelAccountDeletionTests(DeleteAccountBaseTest):

    def test_canceling_deletion_keeps_account_active(self):
        response = self.client.post(
            self.url,
            {"confirm_delete": "no"}
        )

        self.target_user.refresh_from_db()

        self.assertTrue(self.target_user.is_active)


class UnauthorizedAccountDeletionTests(DeleteAccountBaseTest):

    def test_anonymous_user_cannot_delete_account(self):
        self.client.logout()

        response = self.client.post(
            self.url,
            {"confirm_delete": "yes"}
        )

        self.target_user.refresh_from_db()

        self.assertIn(response.status_code, [302, 403])
        self.assertTrue(self.target_user.is_active)

    def test_non_admin_cannot_delete_account(self):
        student = User.objects.create_user(
            username="another_student",
            email="another@example.com",
            password=PASSWORD,
            role=User.Role.STUDENT
        )

        self.client.force_login(student)

        response = self.client.post(
            self.url,
            {"confirm_delete": "yes"}
        )

        self.target_user.refresh_from_db()

        self.assertIn(response.status_code, [302, 403])
        self.assertTrue(self.target_user.is_active)

    def test_staff_member_without_admin_privileges_cannot_delete(self):
        staff_user = User.objects.create_user(
            username="staff",
            email="staff@example.com",
            password=PASSWORD,
            is_staff=True
        )

        self.client.force_login(staff_user)

        response = self.client.post(
            self.url,
            {"confirm_delete": "yes"}
        )

        self.target_user.refresh_from_db()

        self.assertIn(response.status_code, [302, 403])
        self.assertTrue(self.target_user.is_active)


class InvalidAccountDeletionTests(DeleteAccountBaseTest):

    def test_get_request_does_not_delete_account(self):
        self.client.get(self.url)

        self.target_user.refresh_from_db()

        self.assertTrue(self.target_user.is_active)

    def test_unconfirmed_post_does_not_delete_account(self):
        self.client.post(self.url, {})

        self.target_user.refresh_from_db()

        self.assertTrue(self.target_user.is_active)

    def test_nonexistent_account_returns_404(self):
        url = reverse(
            "delete_account",
            args=[999999]
        )

        response = self.client.post(
            url,
            {"confirm_delete": "yes"}
        )

        self.assertEqual(response.status_code, 404)
