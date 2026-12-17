"""Acceptance tests for PB-17: an instructor edits the accounts of students in their courses.

Each class below is one scenario from the PB-17 story:
  1. Edit student information
  2. Reset student password
  3. Student not in the instructor's courses, or does not exist
  4. Email already in use
  5. Required field left blank
  6. Other roles are denied
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ...models import Course, Enrollment, StaffAssignment


OLD_PASSWORD = "Old-pass-361!"

MSG_UPDATED = "Student account updated."
MSG_SHOWN_ONCE = "Give this password to the student privately. It will not be shown again."
MSG_CONFIRM = "Check the box to confirm the password reset."
MSG_NOT_YOUR_STUDENT = "You can only manage students in the courses you teach."
MSG_NOT_STUDENT_MANAGER = "Only instructors and admins can manage students."
MSG_EMAIL_TAKEN = "Another account already uses this email."
MSG_EMAIL_INVALID = "Enter a valid email address."
MSG_EMPTY_LIST = "No students are enrolled in your courses."


class PB17TestData(TestCase):
    """Shared accounts and courses.

    instructor teaches CS 361; other_instructor teaches CS 431.
    grace is in CS 361, ada is in CS 361 and CS 431, alan is only in CS 431.
    """

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        def account(email, role, first="", last="", **extra):
            return User.objects.create_user(
                username=email, email=email, password=OLD_PASSWORD,
                first_name=first, last_name=last, role=role, **extra,
            )

        cls.instructor = account("instructor@example.test", User.Role.LECTURER, "Barbara", "Liskov")
        cls.other_instructor = account("other.instructor@example.test", User.Role.LECTURER, "Edsger", "Dijkstra")
        cls.ta = account("ta@example.test", User.Role.TA, "Katherine", "Johnson")
        cls.admin = account("admin@example.test", User.Role.ADMIN, "Dana", "Lee")
        cls.grace = account("grace.hopper@example.test", User.Role.STUDENT, "Grace", "Hopper")
        cls.ada = account("ada.lovelace@example.test", User.Role.STUDENT, "Ada", "Lovelace")
        cls.alan = account("alan.turing@example.test", User.Role.STUDENT, "Alan", "Turing")

        cls.cs361 = Course.objects.create(course_type="COMPSCI", course_number="361", course_name="Software Engineering")
        cls.cs431 = Course.objects.create(course_type="COMPSCI", course_number="431", course_name="Programming Languages")
        StaffAssignment.objects.create(course=cls.cs361, user=cls.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        StaffAssignment.objects.create(course=cls.cs361, user=cls.ta, role=StaffAssignment.Role.TA)
        StaffAssignment.objects.create(course=cls.cs431, user=cls.other_instructor, role=StaffAssignment.Role.INSTRUCTOR)
        Enrollment.objects.create(course=cls.cs361, student=cls.grace)
        Enrollment.objects.create(course=cls.cs361, student=cls.ada)
        Enrollment.objects.create(course=cls.cs431, student=cls.ada)
        Enrollment.objects.create(course=cls.cs431, student=cls.alan)

    # ---- helpers ----
    @staticmethod
    def list_url():
        return reverse("students")

    @staticmethod
    def edit_url(student_id):
        return reverse("edit_student", args=[student_id])

    @staticmethod
    def reset_url(student_id):
        return reverse("reset_student_password", args=[student_id])

    def edit_data(self, **overrides):
        return {"first_name": "Grace", "last_name": "Hopper", "email": "grace.hopper@example.test", **overrides}

    def log_in_through_login_page(self, email, password):
        """Use the real login page (PB-01) in a fresh session; return the response."""
        self.client.logout()
        return self.client.post(reverse("login"), {"email": email, "password": password})

    def assert_logged_in_as_student(self, response):
        self.assertRedirects(response, reverse("student_dashboard"), fetch_redirect_response=False)

    def assert_login_failed(self, response):
        self.assertNotEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def assert_unchanged(self, student):
        before = get_user_model().objects.get(pk=student.pk)
        self.assertEqual(
            (before.first_name, before.last_name, before.email, before.username),
            (student.first_name, student.last_name, student.email, student.username),
        )
        self.assertTrue(before.check_password(OLD_PASSWORD))


class StudentListTests(PB17TestData):
    """The Students page lists only students in the instructor's courses."""

    def setUp(self):
        self.client.force_login(self.instructor)

    def test_dashboard_links_to_students_page(self):
        response = self.client.get(reverse("lecturer_dashboard"))
        self.assertContains(response, self.list_url())

    def test_list_shows_only_students_in_my_courses(self):
        response = self.client.get(self.list_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "grace.hopper@example.test")
        self.assertContains(response, "ada.lovelace@example.test")
        self.assertNotContains(response, "alan.turing@example.test")

    def test_student_in_two_of_my_courses_is_listed_once(self):
        StaffAssignment.objects.filter(course=self.cs431).delete()
        StaffAssignment.objects.create(course=self.cs431, user=self.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        response = self.client.get(self.list_url())
        self.assertContains(response, "ada.lovelace@example.test", count=1)
        self.assertContains(response, "alan.turing@example.test")

    def test_list_links_to_edit_and_reset_for_each_student(self):
        response = self.client.get(self.list_url())
        for student in (self.grace, self.ada):
            self.assertContains(response, self.edit_url(student.pk))
            self.assertContains(response, self.reset_url(student.pk))
        self.assertNotContains(response, self.edit_url(self.alan.pk))

    def test_course_filter_shows_one_course(self):
        Enrollment.objects.filter(student=self.ada, course=self.cs361).delete()
        response = self.client.get(self.list_url(), {"course": self.cs361.pk})
        self.assertContains(response, "grace.hopper@example.test")
        self.assertNotContains(response, "ada.lovelace@example.test")

    def test_invalid_course_filter_returns_no_students(self):
        response = self.client.get(self.list_url(), {"course": 999999})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "grace.hopper@example.test")
        self.assertNotContains(response, "ada.lovelace@example.test")

    def test_message_when_no_students_are_enrolled(self):
        Enrollment.objects.filter(course=self.cs361).delete()
        response = self.client.get(self.list_url())
        self.assertContains(response, MSG_EMPTY_LIST)


class AdminStudentManagementTests(PB17TestData):
    def setUp(self):
        self.client.force_login(self.admin)

    def test_admin_dashboard_links_to_student_management(self):
        response = self.client.get(reverse("admin_dashboard"))
        self.assertContains(response, f'href="{self.list_url()}">Manage students</a>')

    def test_admin_can_manage_students_across_courses_and_unenrolled_accounts(self):
        User = get_user_model()
        unenrolled = User.objects.create_user(
            username="unenrolled@example.test", email="unenrolled@example.test",
            password=OLD_PASSWORD, role=User.Role.STUDENT,
        )

        response = self.client.get(self.list_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{reverse("admin_dashboard")}">Dashboard</a>')
        for student in (self.grace, self.ada, self.alan, unenrolled):
            with self.subTest(student=student.email):
                self.assertContains(response, student.email)
                self.assertContains(response, self.edit_url(student.pk))
                self.assertContains(response, self.reset_url(student.pk))

    def test_admin_can_open_edit_and_password_reset_for_students_outside_own_courses(self):
        edit_response = self.client.post(
            self.edit_url(self.alan.pk),
            self.edit_data(first_name="Alan Mathison", email=self.alan.email),
            follow=True,
        )
        reset_response = self.client.get(self.reset_url(self.alan.pk))

        self.assertEqual(edit_response.status_code, 200)
        self.assertContains(edit_response, MSG_UPDATED)
        self.alan.refresh_from_db()
        self.assertEqual(self.alan.first_name, "Alan Mathison")
        self.assertEqual(reset_response.status_code, 200)
        self.assertContains(reset_response, "Reset student password")


class EditStudentInformationTests(PB17TestData):
    """Scenario 1: Edit student information."""

    def setUp(self):
        self.client.force_login(self.instructor)

    def test_edit_page_shows_current_values(self):
        response = self.client.get(self.edit_url(self.grace.pk))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Grace"')
        self.assertContains(response, 'value="Hopper"')
        self.assertContains(response, 'value="grace.hopper@example.test"')

    def test_instructor_edits_student_information(self):
        response = self.client.post(
            self.edit_url(self.grace.pk),
            self.edit_data(first_name="Gracie", last_name="Brewster Hopper", email="g.hopper@example.test"),
            follow=True,
        )
        self.assertRedirects(response, self.list_url())
        self.assertContains(response, MSG_UPDATED)
        self.assertContains(response, "g.hopper@example.test")
        self.grace.refresh_from_db()
        self.assertEqual((self.grace.first_name, self.grace.last_name), ("Gracie", "Brewster Hopper"))
        self.assertEqual(self.grace.email, "g.hopper@example.test")

    def test_email_change_also_changes_the_login(self):
        self.client.post(self.edit_url(self.grace.pk), self.edit_data(email="g.hopper@example.test"))
        self.grace.refresh_from_db()
        self.assertEqual(self.grace.username, "g.hopper@example.test")
        self.assert_logged_in_as_student(self.log_in_through_login_page("g.hopper@example.test", OLD_PASSWORD))
        self.assert_login_failed(self.log_in_through_login_page("grace.hopper@example.test", OLD_PASSWORD))

    def test_email_is_saved_lowercase_and_names_are_trimmed(self):
        self.client.post(
            self.edit_url(self.grace.pk),
            self.edit_data(first_name="  Grace   Brewster ", last_name=" Hopper ", email="  Grace.H@Example.TEST "),
        )
        self.grace.refresh_from_db()
        self.assertEqual(self.grace.first_name, "Grace Brewster")
        self.assertEqual(self.grace.last_name, "Hopper")
        self.assertEqual(self.grace.email, "grace.h@example.test")

    def test_role_and_password_are_not_changed_by_an_edit(self):
        self.client.post(self.edit_url(self.grace.pk), self.edit_data(first_name="Gracie", role="admin", password="x"))
        self.grace.refresh_from_db()
        self.assertEqual(self.grace.role, get_user_model().Role.STUDENT)
        self.assertTrue(self.grace.check_password(OLD_PASSWORD))


class ResetStudentPasswordTests(PB17TestData):
    """Scenario 2: Reset student password."""

    def setUp(self):
        self.client.force_login(self.instructor)

    def reset(self, student=None):
        return self.client.post(self.reset_url((student or self.grace).pk), {"confirm": "on"})

    def test_reset_page_shows_no_password_before_a_reset(self):
        response = self.client.get(self.reset_url(self.grace.pk))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Grace")
        self.assertIsNone(response.context["new_password"])

    def test_confirmed_reset_shows_the_new_password_once(self):
        response = self.reset()
        self.assertEqual(response.status_code, 200)
        password = response.context["new_password"]
        self.assertTrue(password)
        self.assertGreaterEqual(len(password), 12)
        self.assertContains(response, password)
        self.assertContains(response, MSG_SHOWN_ONCE)
        self.assertIn("no-store", response.get("Cache-Control", ""))

        again = self.client.get(self.reset_url(self.grace.pk))
        self.assertNotContains(again, password)
        list_page = self.client.get(self.list_url())
        self.assertNotContains(list_page, password)

    def test_old_password_stops_working_and_new_password_works(self):
        password = self.reset().context["new_password"]
        self.assert_login_failed(self.log_in_through_login_page("grace.hopper@example.test", OLD_PASSWORD))
        self.assert_logged_in_as_student(self.log_in_through_login_page("grace.hopper@example.test", password))

    def test_reset_logs_the_student_out_of_open_sessions(self):
        student_browser = self.client_class()
        student_browser.force_login(self.grace)
        self.assertEqual(student_browser.get(reverse("student_dashboard")).status_code, 200)

        self.reset()

        response = student_browser.get(reverse("student_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_each_reset_gives_a_different_password(self):
        first = self.reset().context["new_password"]
        second = self.reset().context["new_password"]
        self.assertNotEqual(first, second)

    def test_reset_needs_the_confirm_box(self):
        response = self.client.post(self.reset_url(self.grace.pk), {})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, MSG_CONFIRM)
        self.assertIsNone(response.context["new_password"])
        self.assert_unchanged(self.grace)


class StudentNotInMyCoursesTests(PB17TestData):
    """Scenario 3: Student not in the instructor's courses, or does not exist."""

    def setUp(self):
        self.client.force_login(self.instructor)

    def test_unrelated_student_cannot_be_opened(self):
        for url in (self.edit_url(self.alan.pk), self.reset_url(self.alan.pk)):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
                self.assertContains(response, MSG_NOT_YOUR_STUDENT, status_code=403)
                self.assertNotContains(response, "alan.turing@example.test", status_code=403)

    def test_unrelated_student_cannot_be_edited(self):
        response = self.client.post(
            self.edit_url(self.alan.pk),
            {"first_name": "Changed", "last_name": "Changed", "email": "changed@example.test"},
        )
        self.assertEqual(response.status_code, 403)
        self.assert_unchanged(self.alan)

    def test_unrelated_student_password_cannot_be_reset(self):
        response = self.client.post(self.reset_url(self.alan.pk), {"confirm": "on"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("new_password", response.context or {})
        self.assert_unchanged(self.alan)

    def test_missing_student_looks_the_same_as_an_unrelated_one(self):
        missing_id = get_user_model().objects.order_by("-pk").first().pk + 100
        for url in (self.edit_url(missing_id), self.reset_url(missing_id)):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
                self.assertContains(response, MSG_NOT_YOUR_STUDENT, status_code=403)

    def test_staff_accounts_cannot_be_edited_through_student_pages(self):
        for account in (self.ta, self.other_instructor, self.admin):
            with self.subTest(account=account.email):
                response = self.client.post(
                    self.edit_url(account.pk),
                    {"first_name": "Changed", "last_name": "Changed", "email": account.email},
                )
                self.assertEqual(response.status_code, 403)
                self.assert_unchanged(account)


class EmailAlreadyInUseTests(PB17TestData):
    """Scenario 4: Email already in use."""

    def setUp(self):
        self.client.force_login(self.instructor)

    def test_email_of_another_account_is_rejected(self):
        response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(email="ada.lovelace@example.test"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, MSG_EMAIL_TAKEN)
        self.assert_unchanged(self.grace)

    def test_duplicate_check_ignores_case(self):
        response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(email="ADA.Lovelace@Example.TEST"))
        self.assertContains(response, MSG_EMAIL_TAKEN)
        self.assert_unchanged(self.grace)

    def test_email_of_a_student_outside_my_courses_is_also_rejected(self):
        response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(email="alan.turing@example.test"))
        self.assertContains(response, MSG_EMAIL_TAKEN)
        self.assert_unchanged(self.grace)

    def test_student_can_keep_their_own_email(self):
        response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(first_name="Gracie"))
        self.assertRedirects(response, self.list_url(), fetch_redirect_response=False)
        self.grace.refresh_from_db()
        self.assertEqual(self.grace.first_name, "Gracie")


class RequiredFieldBlankTests(PB17TestData):
    """Scenario 5: Required field left blank (and other invalid values)."""

    def setUp(self):
        self.client.force_login(self.instructor)

    def test_each_blank_field_is_reported(self):
        cases = {
            "first_name": "First name is required.",
            "last_name": "Last name is required.",
            "email": "Email is required.",
        }
        for field, message in cases.items():
            with self.subTest(field=field):
                response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(**{field: "   "}))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, message)
                self.assert_unchanged(self.grace)

    def test_all_blank_fields_are_reported_together(self):
        response = self.client.post(self.edit_url(self.grace.pk), {"first_name": "", "last_name": "", "email": ""})
        for message in ("First name is required.", "Last name is required.", "Email is required."):
            self.assertContains(response, message)
        self.assert_unchanged(self.grace)

    def test_malformed_email_is_rejected(self):
        for bad in ("not-an-email", "grace@", "grace hopper@example.test"):
            with self.subTest(email=bad):
                response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(email=bad))
                self.assertContains(response, MSG_EMAIL_INVALID)
                self.assert_unchanged(self.grace)

    def test_name_longer_than_150_characters_is_rejected(self):
        response = self.client.post(self.edit_url(self.grace.pk), self.edit_data(first_name="G" * 151))
        self.assertContains(response, "First name can be at most 150 characters.")
        self.assert_unchanged(self.grace)

    def test_typed_values_are_kept_after_an_error(self):
        response = self.client.post(
            self.edit_url(self.grace.pk), self.edit_data(first_name="Gracie", email="ada.lovelace@example.test"),
        )
        self.assertContains(response, 'value="Gracie"')


class OtherRolesDeniedTests(PB17TestData):
    """Scenario 6: Other roles are denied."""

    def all_pages(self):
        return (self.list_url(), self.edit_url(self.grace.pk), self.reset_url(self.grace.pk))

    def test_ta_and_student_are_denied(self):
        for account in (self.ta, self.grace):
            self.client.force_login(account)
            for url in self.all_pages():
                with self.subTest(account=account.email, url=url):
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 403)
                    self.assertContains(response, MSG_NOT_STUDENT_MANAGER, status_code=403)

    def test_denied_roles_cannot_change_anything(self):
        for account in (self.ta, self.ada):
            self.client.force_login(account)
            with self.subTest(account=account.email):
                edit = self.client.post(self.edit_url(self.grace.pk), self.edit_data(first_name="Changed"))
                reset = self.client.post(self.reset_url(self.grace.pk), {"confirm": "on"})
                self.assertEqual((edit.status_code, reset.status_code), (403, 403))
                self.assert_unchanged(self.grace)

    def test_inactive_instructor_is_denied(self):
        get_user_model().objects.filter(pk=self.instructor.pk).update(is_active=False)
        self.client.force_login(self.instructor)
        for url in self.all_pages():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertIn(response.status_code, (302, 403))
                self.assertNotContains(response, "grace.hopper@example.test", status_code=response.status_code)

    def test_anonymous_user_goes_to_login(self):
        for url in self.all_pages():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response["Location"])
