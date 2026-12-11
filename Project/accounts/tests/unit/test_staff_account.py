"""
PB 4 - As an administrator, I want to create staff accounts so that
instructors and TAs can access the courses and office-hour features
they are responsible for.

One test class per acceptance scenario, plus form-level unit tests.

Adjust these if your project differs:
  * URL name: "create_staff_account"  (path /staff/create/)
  * Template: "staff/create_staff_account.html"
  * Form import path (bottom of file)
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

User = get_user_model()

URL_NAME = "create_staff_account"
TEMPLATE = "accounts/staff/create_staff_account.html"
PASSWORD = "A-strong-test-password-42!"


class PB4Base(TestCase):
    def setUp(self):
        self.url = reverse(URL_NAME)
        self.instructor_group, _ = Group.objects.get_or_create(name="Instructor")
        self.ta_group, _ = Group.objects.get_or_create(name="TA")
        self.student_group, _ = Group.objects.get_or_create(name="Student")

        self.admin = User.objects.create_superuser(
            username="administrator", email="admin@example.test", password=PASSWORD
        )
        self.client.force_login(self.admin)

    # ---- helpers ----
    def submit(
        self,
        first_name="Ada",
        last_name="Lovelace",
        email="ada@example.test",
        role="instructor",
        password=PASSWORD,
        confirm_password=PASSWORD,
    ):
        """POST without following redirects so status codes stay visible."""
        return self.client.post(
            self.url,
            {
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "role": role,
                "password": password,
                "confirm_password": confirm_password,
            },
        )

    def feedback(self, response):
        """Only what the admin is told: flash messages + form errors.
        (Not the whole page, which always contains words like 'email'/'required'.)"""
        messages = " ".join(str(m) for m in get_messages(response.wsgi_request))
        form = (response.context or {}).get("form") if response.context else None
        errors = str(form.errors) if form is not None else ""
        return f"{messages} {errors}".lower()

    def assert_not_created(self, response, count_before):
        self.assertEqual(response.status_code, 200)  # form re-rendered, not redirected
        self.assertTemplateUsed(response, TEMPLATE)
        self.assertEqual(User.objects.count(), count_before)


# ---------------------------------------------------------------------
# Scenario 1: Successfully create a staff account
# ---------------------------------------------------------------------
class SuccessfullyCreateStaffAccountTests(PB4Base):
    def test_create_page_loads_with_empty_form(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, TEMPLATE)
        self.assertFalse(response.context["form"].is_bound)

    def test_creates_instructor_account(self):
        before = User.objects.count()
        response = self.submit(email="ada@example.test", role="instructor")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(User.objects.count(), before + 1)

        account = User.objects.get(email="ada@example.test")
        self.assertEqual(account.first_name, "Ada")
        self.assertEqual(account.last_name, "Lovelace")
        self.assertEqual(account.get_full_name(), "Ada Lovelace")
        self.assertTrue(account.is_staff)
        self.assertFalse(account.is_superuser)
        self.assertEqual(
            list(account.groups.values_list("name", flat=True)), ["Instructor"]
        )

    def test_creates_ta_account(self):
        response = self.submit(
            first_name="Grace", last_name="Hopper", email="grace@example.test", role="ta"
        )

        self.assertEqual(response.status_code, 302)
        account = User.objects.get(email="grace@example.test")
        self.assertEqual(account.first_name, "Grace")
        self.assertEqual(account.last_name, "Hopper")
        self.assertTrue(account.is_staff)
        self.assertEqual(list(account.groups.values_list("name", flat=True)), ["TA"])

    def test_new_account_has_hashed_password_and_username(self):
        self.submit(email="pw@example.test")
        account = User.objects.get(email="pw@example.test")
        self.assertTrue(account.has_usable_password())
        self.assertNotEqual(account.password, PASSWORD)
        self.assertTrue(account.check_password(PASSWORD))
        self.assertTrue(account.username)

    def test_first_and_last_names_are_stored_separately(self):
        self.submit(first_name="  Ada  ", last_name="  Lovelace  ", email="single@example.test")
        account = User.objects.get(email="single@example.test")
        self.assertEqual(account.first_name, "Ada")
        self.assertEqual(account.last_name, "Lovelace")
        self.assertEqual(account.get_full_name(), "Ada Lovelace")

    def test_internal_name_whitespace_is_normalized(self):
        self.submit(
            first_name="  Ada   Byron  ",
            last_name=" Lovelace  ",
            email="spaces@example.test",
        )
        account = User.objects.get(email="spaces@example.test")
        self.assertEqual(account.first_name, "Ada Byron")
        self.assertEqual(account.last_name, "Lovelace")
        self.assertEqual(account.get_full_name(), "Ada Byron Lovelace")

    def test_password_confirmation_mismatch_blocks_creation(self):
        before = User.objects.count()
        response = self.submit(confirm_password="different-password")
        self.assert_not_created(response, before)
        self.assertIn("confirm_password", response.context["form"].errors)
        self.assertIn("do not match", self.feedback(response))

    def test_weak_password_blocks_creation(self):
        before = User.objects.count()
        response = self.submit(password="123", confirm_password="123")
        self.assert_not_created(response, before)
        self.assertIn("password", response.context["form"].errors)

    def test_password_fields_are_masked_and_not_refilled(self):
        from django import forms

        response = self.client.post(
            self.url,
            {
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.test",
                "role": "instructor",
                "password": "123",
                "confirm_password": "123",
            },
        )
        self.assertIsInstance(
            response.context["form"].fields["password"].widget,
            forms.PasswordInput,
        )
        self.assertIsInstance(
            response.context["form"].fields["confirm_password"].widget,
            forms.PasswordInput,
        )
        self.assertNotContains(response, 'value="123"')
        self.assertNotContains(response, 'value="A-strong-test-password-42!"')

    def test_success_message_is_shown(self):
        response = self.client.post(
            self.url,
            {
                "first_name": "Msg",
                "last_name": "Test",
                "email": "msg@example.test",
                "role": "ta",
                "password": PASSWORD,
                "confirm_password": PASSWORD,
            },
            follow=True,
        )
        self.assertTrue(list(get_messages(response.wsgi_request)))

    def test_role_is_case_insensitive_and_trimmed(self):
        cases = [
            ("INSTRUCTOR", "Instructor"),
            ("Instructor", "Instructor"),
            ("  ta ", "TA"),
            ("TA", "TA"),
        ]
        for i, (role, expected) in enumerate(cases):
            with self.subTest(role=role):
                email = f"case{i}@example.test"
                response = self.submit(email=email, role=role)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(
                    User.objects.get(email=email).groups.filter(name=expected).exists()
                )

    def test_email_whitespace_is_stripped(self):
        response = self.submit(email="  padded@example.test  ")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(email="padded@example.test").exists())

    def test_same_names_get_unique_usernames(self):
        self.submit(first_name="Same", last_name="Name", email="s1@example.test")
        self.submit(first_name="Same", last_name="Name", email="s2@example.test")
        usernames = User.objects.filter(
            email__in=["s1@example.test", "s2@example.test"]
        ).values_list("username", flat=True)
        self.assertEqual(len(set(usernames)), 2)

    def test_missing_role_group_is_created(self):
        Group.objects.filter(name="TA").delete()
        response = self.submit(email="newgroup@example.test", role="ta")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Group.objects.filter(name="TA").exists())


# ---------------------------------------------------------------------
# Scenario 2: Duplicate staff account
# ---------------------------------------------------------------------
class DuplicateStaffAccountTests(PB4Base):
    def setUp(self):
        super().setUp()
        User.objects.create_user(
            username="ada-existing",
            first_name="Ada Lovelace",
            email="ada@example.test",
            password=PASSWORD,
            is_staff=True,
        )

    def test_duplicate_is_not_created_and_admin_is_informed(self):
        before = User.objects.count()
        response = self.submit(email="ada@example.test")

        self.assert_not_created(response, before)
        self.assertEqual(User.objects.filter(email="ada@example.test").count(), 1)
        self.assertIn("already exists", self.feedback(response))

    def test_duplicate_check_ignores_case(self):
        before = User.objects.count()
        response = self.submit(email="ADA@Example.TEST")

        self.assert_not_created(response, before)
        self.assertIn("already exists", self.feedback(response))

    def test_duplicate_check_ignores_surrounding_whitespace(self):
        before = User.objects.count()
        response = self.submit(email="  ada@example.test ")

        self.assert_not_created(response, before)
        self.assertIn("already exists", self.feedback(response))

    def test_duplicate_with_a_different_role_is_still_rejected(self):
        before = User.objects.count()
        response = self.submit(email="ada@example.test", role="ta")

        self.assert_not_created(response, before)
        self.assertIn("already exists", self.feedback(response))

    def test_no_group_membership_added_to_existing_account(self):
        self.submit(email="ada@example.test", role="ta")
        existing = User.objects.get(email="ada@example.test")
        self.assertFalse(existing.groups.filter(name="TA").exists())


# ---------------------------------------------------------------------
# Scenario 3: Missing or invalid information
# ---------------------------------------------------------------------
class MissingOrInvalidInformationTests(PB4Base):
    EXPECTED = ("required", "invalid", "pop up", "popup")

    def test_each_missing_field_blocks_creation_and_shows_message(self):
        for field in (
            "first_name",
            "last_name",
            "email",
            "role",
            "password",
            "confirm_password",
        ):
            with self.subTest(missing=field):
                before = User.objects.count()
                response = self.submit(**{field: ""})
                self.assert_not_created(response, before)
                text = self.feedback(response)
                self.assertTrue(any(t in text for t in self.EXPECTED), text)

    def test_all_fields_blank(self):
        before = User.objects.count()
        response = self.client.post(self.url, {})
        self.assert_not_created(response, before)
        self.assertTrue(any(t in self.feedback(response) for t in self.EXPECTED))

    def test_whitespace_only_fields_are_treated_as_missing(self):
        for field in ("first_name", "last_name", "email", "role"):
            with self.subTest(blank=field):
                before = User.objects.count()
                response = self.submit(**{field: "   "})
                self.assert_not_created(response, before)

    def test_invalid_role_blocks_creation(self):
        for bad_role in ("invalid_role", "student", "admin", "superuser"):
            with self.subTest(role=bad_role):
                before = User.objects.count()
                response = self.submit(role=bad_role)
                self.assert_not_created(response, before)
                text = self.feedback(response)
                self.assertTrue(any(t in text for t in self.EXPECTED), text)

    def test_name_fields_over_150_characters_are_rejected(self):
        before = User.objects.count()
        response = self.submit(first_name="x" * 151)
        self.assert_not_created(response, before)
        response = self.submit(last_name="x" * 151)
        self.assert_not_created(response, before)

    def test_failed_creation_adds_no_group_membership(self):
        before = User.groups.through.objects.count()
        self.submit(first_name="")
        self.assertEqual(User.groups.through.objects.count(), before)


# ---------------------------------------------------------------------
# Scenario 4: Invalid email format
# ---------------------------------------------------------------------
class InvalidEmailFormatTests(PB4Base):
    BAD_EMAILS = [
        "ada.example.test",       # missing @
        "ada@",                   # missing domain
        "@example.test",          # missing local part
        "ada example.test",       # space, no @
        "ada @example.test",      # space in local part
        "ada@exam ple.test",      # space in domain
        "ada@@example.test",      # double @
    ]

    def test_malformed_emails_do_not_create_account(self):
        for bad in self.BAD_EMAILS:
            with self.subTest(email=bad):
                before = User.objects.count()
                response = self.submit(email=bad)
                self.assert_not_created(response, before)

    def test_admin_is_told_about_the_email_problem(self):
        for bad in self.BAD_EMAILS:
            with self.subTest(email=bad):
                response = self.submit(email=bad)
                text = self.feedback(response)
                self.assertTrue(
                    any(t in text for t in ("email", "valid", "pop up", "popup")), text
                )

    def test_error_is_attached_to_the_email_field(self):
        response = self.submit(email="ada.example.test")
        self.assertIn("email", response.context["form"].errors)

    def test_other_fields_do_not_report_errors(self):
        response = self.submit(email="ada.example.test")
        errors = response.context["form"].errors
        self.assertNotIn("first_name", errors)
        self.assertNotIn("last_name", errors)
        self.assertNotIn("role", errors)


# ---------------------------------------------------------------------
# Scenario 5: Unauthorized user attempts to create a staff account
# ---------------------------------------------------------------------
class UnauthorizedAccessTests(PB4Base):
    def make_user(self, username, group=None, staff=False):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.test",
            password=PASSWORD,
            is_staff=staff,
        )
        if group:
            user.groups.add(group)
        return user

    def test_anonymous_user_is_redirected_to_login(self):
        self.client.logout()
        for method in ("get", "post"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("login", response["Location"].lower())

    def test_non_admin_users_are_denied_get(self):
        users = [
            self.make_user("student_user", self.student_group),
            self.make_user("instructor_user", self.instructor_group, staff=True),
            self.make_user("ta_user", self.ta_group, staff=True),
        ]
        for user in users:
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(self.url)
                self.assertIn(response.status_code, (302, 403))
                if response.status_code == 302:
                    self.assertNotEqual(response["Location"], self.url)

    def test_non_admin_users_cannot_create_accounts(self):
        users = [
            self.make_user("student_user", self.student_group),
            self.make_user("instructor_user", self.instructor_group, staff=True),
            self.make_user("ta_user", self.ta_group, staff=True),
        ]
        for user in users:
            with self.subTest(user=user.username):
                self.client.force_login(user)
                before = User.objects.count()
                response = self.submit(email="sneaky@example.test")
                self.assertIn(response.status_code, (302, 403))
                self.assertEqual(User.objects.count(), before)
                self.assertFalse(User.objects.filter(email="sneaky@example.test").exists())

    def test_denied_user_does_not_see_the_create_form(self):
        self.client.force_login(self.make_user("ta_user", self.ta_group, staff=True))
        response = self.client.get(self.url, follow=True)
        self.assertTemplateNotUsed(response, TEMPLATE)

    def test_is_staff_without_superuser_is_not_enough(self):
        staff_only = self.make_user("staff_only", staff=True)
        self.client.force_login(staff_only)
        self.assertIn(self.client.get(self.url).status_code, (302, 403))


# ---------------------------------------------------------------------
# Form-level unit tests (no client, no views)
# ---------------------------------------------------------------------

from accounts.forms import CreateStaffAccountForm

class CreateStaffAccountFormTests(TestCase):
    def setUp(self):
        if CreateStaffAccountForm is None:
            self.skipTest("Could not import CreateStaffAccountForm; fix the import path.")
        Group.objects.get_or_create(name="Instructor")
        Group.objects.get_or_create(name="TA")

    def form(self, **overrides):
        data = {
            "first_name": "Ada",
            "last_name": "Lovelace",
            "email": "ada@example.test",
            "role": "instructor",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
        }
        data.update(overrides)
        return CreateStaffAccountForm(data)

    def test_valid_data(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_all_fields_required(self):
        form = CreateStaffAccountForm({})
        self.assertFalse(form.is_valid())
        self.assertEqual(
            set(form.errors),
            {
                "first_name",
                "last_name",
                "email",
                "role",
                "password",
                "confirm_password",
            },
        )

    def test_clean_email_strips_whitespace(self):
        form = self.form(email="  ada@example.test  ")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["email"], "ada@example.test")

    def test_clean_email_rejects_existing_email_case_insensitively(self):
        User.objects.create_user(username="x", email="ada@example.test", password=PASSWORD)
        form = self.form(email="ADA@example.test")
        self.assertFalse(form.is_valid())
        self.assertIn("already exists", str(form.errors["email"]).lower())

    def test_clean_email_rejects_malformed_addresses(self):
        for bad in ("ada.example.test", "ada@", "@example.test", "a b@example.test"):
            with self.subTest(email=bad):
                form = self.form(email=bad)
                self.assertFalse(form.is_valid())
                self.assertIn("email", form.errors)

    def test_clean_role_accepts_both_roles_in_any_case(self):
        for role in ("instructor", "INSTRUCTOR", " Instructor ", "ta", "TA", " Ta "):
            with self.subTest(role=role):
                form = self.form(role=role, email=f"{abs(hash(role))}@example.test")
                self.assertTrue(form.is_valid(), form.errors)

    def test_clean_role_rejects_unknown_roles(self):
        for role in ("student", "admin", "invalid_role"):
            with self.subTest(role=role):
                form = self.form(role=role)
                self.assertFalse(form.is_valid())
                self.assertIn("role", form.errors)

    def test_clean_role_creates_group_when_missing(self):
        Group.objects.filter(name="TA").delete()
        form = self.form(role="ta", email="g@example.test")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(Group.objects.filter(name="TA").exists())

    def test_name_fields_max_length_150(self):
        self.assertTrue(
            self.form(first_name="x" * 150, last_name="y" * 150).is_valid()
        )
        self.assertFalse(self.form(first_name="x" * 151).is_valid())
        self.assertFalse(self.form(last_name="y" * 151).is_valid())

    def test_password_confirmation_must_match(self):
        form = self.form(confirm_password="different-password")
        self.assertFalse(form.is_valid())
        self.assertIn("confirm_password", form.errors)

    def test_password_is_checked_by_django_validators(self):
        form = self.form(password="123", confirm_password="123")
        self.assertFalse(form.is_valid())
        self.assertIn("password", form.errors)

    def test_password_similar_to_user_name_is_rejected(self):
        form = self.form(password="Ada Lovelace", confirm_password="Ada Lovelace")
        self.assertFalse(form.is_valid())
        self.assertIn("password", form.errors)

    def test_form_does_not_create_a_user(self):
        before = User.objects.count()
        self.form().is_valid()
        self.assertEqual(User.objects.count(), before)
