"""Acceptance scenarios for PB-16 batch add/update student accounts.

These tests exercise the batch student page end to end through HTTP
requests, covering every acceptance criterion in the PB-16 high-level
design: uploading a new student, uploading an existing student, invalid
student data, and missing course/section selection.
"""

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import Client, TestCase
from django.urls import reverse

from ...models import Course, Enrollment, Section, StaffAssignment
from ...roles import INSTRUCTOR


class BatchStudentAccountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user(
            username="admin@example.test", email="admin@example.test",
            password="test-admin-password", role=User.Role.ADMIN,
        )
        cls.instructor = User.objects.create_user(
            username="instructor@example.test", email="instructor@example.test",
            password="test-instructor-password", role=User.Role.LECTURER,
        )
        cls.ta = User.objects.create_user(
            username="ta@example.test", email="ta@example.test", role=User.Role.TA,
        )
        cls.student = User.objects.create_user(
            username="student@example.test", email="student@example.test",
            password="original-password", first_name="Existing", last_name="Student",
            role=User.Role.STUDENT,
        )
        cls.course = Course.objects.create(
            course_type="COMPSCI", course_number="361", course_name="Software Engineering",
        )
        cls.other_course = Course.objects.create(
            course_type="MATH", course_number="101", course_name="Calculus",
        )
        StaffAssignment.objects.create(
            course=cls.course, user=cls.instructor, role=INSTRUCTOR,
        )
        cls.section1 = Section.objects.create(
            course=cls.course, section_number="801", section_type=Section.Type.LAB,
            start_time="11:30", end_time="13:15",
        )
        cls.section2 = Section.objects.create(
            course=cls.course, section_number="802", section_type=Section.Type.LAB,
            start_time="14:00", end_time="15:45",
        )
        cls.foreign_section = Section.objects.create(
            course=cls.other_course, section_number="801", section_type=Section.Type.LAB,
            start_time="11:30", end_time="13:15",
        )
        cls.batch_url = reverse("courses:batch_students")

    def setUp(self):
        self.client.force_login(self.admin)

    def payload(self, **overrides):
        data = {
            "course": str(self.course.pk),
            "sections": [str(self.section1.pk), str(self.section2.pk)],
            "student_data": "",
        }
        data.update(overrides)
        return data

    def record_snapshot(self):
        return {
            model.__name__: list(model.objects.order_by("pk").values())
            for model in (Course, Section, StaffAssignment, Enrollment, get_user_model())
        }

    def assert_rejected(self, data):
        before = self.record_snapshot()
        response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(before, self.record_snapshot())
        return response

    def test_admin_sees_all_courses_and_the_page_renders_both_lists(self):
        response = self.client.get(self.batch_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.context["form"].fields["course"].queryset),
            {self.course, self.other_course},
        )
        self.assertContains(response, 'name="course"')
        self.assertContains(response, 'name="sections"')
        self.assertContains(response, 'name="student_data"')

    def test_lecturer_only_sees_their_assigned_courses(self):
        self.client.force_login(self.instructor)
        response = self.client.get(self.batch_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context["form"].fields["course"].queryset),
            [self.course],
        )

    def test_lecturer_cannot_enroll_into_a_course_they_are_not_assigned_to(self):
        self.client.force_login(self.instructor)
        response = self.assert_rejected(self.payload(
            course=str(self.other_course.pk),
            sections=[str(self.foreign_section.pk)],
            student_data="new@example.com, New, Student\n",
        ))
        self.assertIn("course", response.context["form"].errors)
        self.assertFalse(get_user_model().objects.filter(email__iexact="new@example.com").exists())

    def test_upload_new_student_creates_account_with_name_email_and_enrollment(self):
        data = self.payload(student_data="new.student@example.com, New, Student\n")
        response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        user = get_user_model().objects.get(email__iexact="new.student@example.com")
        self.assertEqual((user.first_name, user.last_name), ("New", "Student"))
        self.assertEqual(user.role, get_user_model().Role.STUDENT)
        self.assertTrue(user.check_password("ChangeMe"))
        enrollment = Enrollment.objects.get(course=self.course, student=user)
        self.assertEqual(
            set(enrollment.sections.values_list("pk", flat=True)),
            {self.section1.pk, self.section2.pk},
        )
        self.assertContains(response, "1 accounts created")

    def test_upload_existing_student_does_not_create_or_alter_the_account(self):
        before = get_user_model().objects.get(pk=self.student.pk).password
        data = self.payload(student_data=f"{self.student.email}, Changed, Name\n")
        response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user_model().objects.count(), 4)
        self.student.refresh_from_db()
        self.assertEqual(self.student.password, before)
        self.assertTrue(self.student.check_password("original-password"))
        self.assertEqual((self.student.first_name, self.student.last_name), ("Existing", "Student"))
        enrollment = Enrollment.objects.get(course=self.course, student=self.student)
        self.assertEqual(
            set(enrollment.sections.values_list("pk", flat=True)),
            {self.section1.pk, self.section2.pk},
        )
        self.assertContains(response, "1 existing accounts updated")

    def test_existing_enrollment_is_not_duplicated_and_gains_new_sections(self):
        Enrollment.objects.create(course=self.course, student=self.student)
        data = self.payload(
            sections=[str(self.section1.pk)],
            student_data=f"{self.student.email}, Existing, Student\n",
        )
        response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Enrollment.objects.filter(course=self.course, student=self.student).count(), 1)
        self.assertEqual(
            set(Enrollment.objects.get(course=self.course, student=self.student).sections.values_list("pk", flat=True)),
            {self.section1.pk},
        )

    def test_invalid_student_records_are_not_created_and_errors_are_shown(self):
        data = self.payload(student_data=(
            "missing-at-sign.example.com, No, At\n"
            "ada@example.com, Ada\n"
            "blank@example.com, , Blank\n"
            "good@example.com, Good, Student\n"
        ))
        response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(email__iexact="missing-at-sign.example.com").exists())
        self.assertFalse(get_user_model().objects.filter(email__iexact="ada@example.com").exists())
        self.assertFalse(get_user_model().objects.filter(email__iexact="blank@example.com").exists())
        self.assertTrue(get_user_model().objects.filter(email__iexact="good@example.com").exists())
        self.assertContains(response, "Line 1")
        self.assertContains(response, "Line 2")
        self.assertContains(response, "Line 3")
        self.assertContains(response, "Some records could not be processed")

    def test_missing_or_malformed_email_is_rejected(self):
        for email in ("not-an-email", "ada@", "@example.com"):
            with self.subTest(email=email):
                before = self.record_snapshot()
                response = self.client.post(self.batch_url, self.payload(student_data=f"{email}, Ada, Lovelace\n"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(before, self.record_snapshot())
                self.assertContains(response, "could not be processed")

    def test_blank_paste_box_reports_an_error_and_changes_nothing(self):
        before = self.record_snapshot()
        response = self.assert_rejected(self.payload(student_data=""))
        self.assertContains(response, "No student data")

    def test_whitespace_only_paste_box_changes_nothing(self):
        before = self.record_snapshot()
        response = self.assert_rejected(self.payload(student_data="\n  \n"))
        self.assertContains(response, "No student data")
        self.assertEqual(before, self.record_snapshot())

    def test_missing_course_creates_and_updates_nothing(self):
        before = self.record_snapshot()
        response = self.assert_rejected(self.payload(
            course="", student_data="new@example.com, New, Student\n",
        ))
        self.assertIn("course", response.context["form"].errors)
        self.assertFalse(get_user_model().objects.filter(email__iexact="new@example.com").exists())

    def test_missing_sections_creates_and_updates_nothing(self):
        before = self.record_snapshot()
        response = self.assert_rejected(self.payload(
            sections=[], student_data="new@example.com, New, Student\n",
        ))
        self.assertIn("sections", response.context["form"].errors)
        self.assertFalse(get_user_model().objects.filter(email__iexact="new@example.com").exists())

    def test_sections_from_a_different_course_are_rejected(self):
        response = self.assert_rejected(self.payload(
            sections=[str(self.section1.pk), str(self.foreign_section.pk)],
            student_data="new@example.com, New, Student\n",
        ))
        self.assertIn("sections", response.context["form"].errors)

    def test_batch_failure_rolls_back_partial_writes(self):
        from unittest.mock import patch

        from ... import services

        data = self.payload(student_data=(
            "first@example.com, First, Student\nsecond@example.com, Second, Student\n"
        ))
        with patch.object(
            services, "enroll_student", side_effect=[None, DatabaseError("Simulated write failure")],
        ), self.assertLogs("ProjectApp.views", level="ERROR"):
            response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(email__iexact="first@example.com").exists())
        self.assertFalse(Enrollment.objects.exists())

    def test_anonymous_visitors_are_redirected_to_login(self):
        self.client.logout()
        before = self.record_snapshot()
        self.assertRedirects(self.client.get(self.batch_url), f"{reverse('login')}?next={self.batch_url}")
        self.assertRedirects(
            self.client.post(self.batch_url, self.payload(student_data="new@example.com, New, Student\n")),
            f"{reverse('login')}?next={self.batch_url}",
        )
        self.assertEqual(before, self.record_snapshot())

    def test_ta_and_student_roles_cannot_access_the_page(self):
        for user in (self.ta, self.student):
            with self.subTest(user=user.email):
                self.client.force_login(user)
                before = self.record_snapshot()
                self.assertEqual(self.client.get(self.batch_url).status_code, 403)
                self.assertEqual(
                    self.client.post(self.batch_url, self.payload(student_data="new@example.com, New, Student\n")).status_code,
                    403,
                )
                self.assertEqual(before, self.record_snapshot())

    def test_csrf_is_required_for_posting(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin)
        before = self.record_snapshot()
        response = csrf_client.post(self.batch_url, self.payload(student_data="new@example.com, New, Student\n"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(before, self.record_snapshot())

    def test_multiple_records_in_one_upload_are_all_processed(self):
        data = self.payload(student_data=(
            "one@example.com, One, Student\n"
            "two@example.com, Two, Student\n"
            f"{self.student.email}, Existing, Student\n"
        ))
        response = self.client.post(self.batch_url, data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 accounts created")
        self.assertContains(response, "1 existing accounts updated")
        self.assertEqual(
            Enrollment.objects.filter(course=self.course).count(),
            3,
        )