from datetime import time

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from ProjectApp.models import Course, Enrollment, Section, StaffAssignment


PASSWORD = "Safe-password-123"


class StudentLoginCourseVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            username="student@example.test",
            email="student@example.test",
            password=PASSWORD,
            role=User.Role.STUDENT,
        )
        cls.other_student = User.objects.create_user(
            username="other@example.test",
            email="other@example.test",
            password=PASSWORD,
            role=User.Role.STUDENT,
        )
        cls.lecturer = User.objects.create_user(
            username="lecturer@example.test",
            email="lecturer@example.test",
            role=User.Role.LECTURER,
            first_name="Ada",
            last_name="Lovelace",
        )
        cls.course = Course.objects.create(
            course_type="CS",
            course_number="361",
            course_name="Software Engineering",
        )
        cls.other_course = Course.objects.create(
            course_type="MATH",
            course_number="240",
            course_name="Discrete Math",
        )
        StaffAssignment.objects.create(
            course=cls.course,
            user=cls.lecturer,
            role=StaffAssignment.Role.INSTRUCTOR,
        )
        cls.section = Section.objects.create(
            course=cls.course,
            section_number="401",
            section_type=Section.Type.LECTURE,
            start_time=time(9, 30),
            end_time=time(10, 45),
            staff=cls.lecturer,
        )
        enrollment = Enrollment.objects.create(course=cls.course, student=cls.student)
        enrollment.sections.add(cls.section)
        Enrollment.objects.create(course=cls.other_course, student=cls.other_student)

    def test_student_login_shows_only_their_enrolled_course_and_sections(self):
        login_response = self.client.post(
            reverse("login"),
            {"email": self.student.email, "password": PASSWORD},
        )

        self.assertRedirects(
            login_response,
            reverse("student_dashboard"),
            fetch_redirect_response=False,
        )
        dashboard_response = self.client.get(reverse("student_dashboard"))

        self.assertEqual(dashboard_response.status_code, 200)
        for text in (
            "CS 361",
            "Software Engineering",
            "Lecture 401",
            "9:30 AM–10:45 AM",
            "Ada (Instructor)",
        ):
            with self.subTest(text=text):
                self.assertContains(dashboard_response, text)
        self.assertNotContains(dashboard_response, "MATH 240")
        self.assertNotContains(dashboard_response, "Discrete Math")

    def test_invalid_login_does_not_grant_access_to_student_dashboard(self):
        login_response = self.client.post(
            reverse("login"),
            {"email": self.student.email, "password": "incorrect-password"},
        )

        self.assertEqual(login_response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertRedirects(
            self.client.get(reverse("student_dashboard")),
            f"/login/?next={reverse('student_dashboard')}",
            fetch_redirect_response=False,
        )


class BatchEnrollmentLoginVisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="admin@example.test",
            email="admin@example.test",
            password=PASSWORD,
            role=User.Role.ADMIN,
        )
        cls.existing_student = User.objects.create_user(
            username="existing@example.test",
            email="existing@example.test",
            password=PASSWORD,
            first_name="Existing",
            last_name="Student",
            role=User.Role.STUDENT,
        )
        cls.course = Course.objects.create(
            course_type="CS",
            course_number="361",
            course_name="Software Engineering",
        )
        cls.lecture = Section.objects.create(
            course=cls.course,
            section_number="401",
            section_type=Section.Type.LECTURE,
            start_time=time(9, 30),
            end_time=time(10, 45),
        )
        Section.objects.create(
            course=cls.course,
            section_number="801",
            section_type=Section.Type.LAB,
            start_time=time(14),
            end_time=time(15, 50),
        )

    def setUp(self):
        self.batch_url = reverse("courses:batch_students")
        login_response = self.client.post(
            reverse("login"),
            {"email": self.admin.email, "password": PASSWORD},
        )
        self.assertRedirects(
            login_response,
            reverse("admin_dashboard"),
            fetch_redirect_response=False,
        )

    def upload_student(self, student_data):
        return self.client.post(
            self.batch_url,
            {
                "course": str(self.course.pk),
                "sections": [str(self.lecture.pk)],
                "student_data": student_data,
            },
        )

    def assert_student_dashboard_shows_enrollment(self, student, password):
        self.client.logout()
        login_response = self.client.post(
            reverse("login"),
            {"email": student.email, "password": password},
        )
        self.assertRedirects(
            login_response,
            reverse("student_dashboard"),
            fetch_redirect_response=False,
        )

        dashboard_response = self.client.get(reverse("student_dashboard"))
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertContains(dashboard_response, "CS 361")
        self.assertContains(dashboard_response, "Software Engineering")
        self.assertContains(dashboard_response, "Lecture 401")
        self.assertNotContains(dashboard_response, "Lab 801")

    def test_batch_created_student_can_log_in_and_see_only_selected_sections(self):
        upload_response = self.upload_student("new.student@example.test, New, Student\n")

        self.assertEqual(upload_response.status_code, 200)
        self.assertContains(upload_response, "1 accounts created")
        student = User.objects.get(email="new.student@example.test")
        enrollment = Enrollment.objects.get(course=self.course, student=student)
        self.assertEqual(
            set(enrollment.sections.values_list("pk", flat=True)),
            {self.lecture.pk},
        )

        self.assert_student_dashboard_shows_enrollment(student, "ChangeMe")

    def test_batch_enrollment_preserves_existing_student_login(self):
        upload_response = self.upload_student(
            f"{self.existing_student.email}, Changed, Name\n"
        )

        self.assertEqual(upload_response.status_code, 200)
        self.assertContains(upload_response, "1 existing accounts updated")
        self.existing_student.refresh_from_db()
        self.assertEqual(
            (self.existing_student.first_name, self.existing_student.last_name),
            ("Existing", "Student"),
        )
        self.assertTrue(self.existing_student.check_password(PASSWORD))
        enrollment = Enrollment.objects.get(course=self.course, student=self.existing_student)
        self.assertEqual(
            set(enrollment.sections.values_list("pk", flat=True)),
            {self.lecture.pk},
        )

        self.assert_student_dashboard_shows_enrollment(self.existing_student, PASSWORD)
