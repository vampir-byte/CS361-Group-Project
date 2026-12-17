from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from ProjectApp.models import Course, Section


PASSWORD = "Safe-password-123"


class CourseSetupEnrollmentIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="admin@example.test",
            email="admin@example.test",
            password=PASSWORD,
            role=User.Role.ADMIN,
        )
        cls.lecturer = User.objects.create_user(
            username="lecturer@example.test",
            email="lecturer@example.test",
            password=PASSWORD,
            first_name="Ada",
            role=User.Role.LECTURER,
        )
        cls.ta = User.objects.create_user(
            username="ta@example.test",
            email="ta@example.test",
            password=PASSWORD,
            first_name="Grace",
            role=User.Role.TA,
        )

    def test_admin_course_setup_batch_enrollment_and_student_dashboard(self):
        admin_login = self.client.post(
            reverse("login"),
            {"email": self.admin.email, "password": PASSWORD},
        )
        self.assertRedirects(
            admin_login,
            reverse("admin_dashboard"),
            fetch_redirect_response=False,
        )

        course_response = self.client.post(
            reverse("courses:create"),
            {
                "course_type": "COMPSCI",
                "course_number": "361",
                "course_name": "Software Engineering",
                "lecturer": str(self.lecturer.pk),
                "sections-TOTAL_FORMS": "1",
                "sections-INITIAL_FORMS": "0",
                "sections-0-section_number": "801",
                "sections-0-section_type": "lab",
                "sections-0-start_time": "11:30",
                "sections-0-end_time": "13:15",
                "sections-0-staff": str(self.ta.pk),
            },
            follow=True,
        )
        self.assertEqual(course_response.status_code, 200)
        self.assertContains(course_response, "Course COMPSCI 361 was created successfully.")

        course = Course.objects.get(course_type="COMPSCI", course_number="361")
        section = Section.objects.get(course=course, section_number="801")
        self.assertContains(self.client.get(reverse("courses:batch_students")), "COMPSCI 361")
        enrollment_response = self.client.post(
            reverse("courses:batch_students"),
            {
                "course": str(course.pk),
                "sections": [str(section.pk)],
                "student_data": "new.student@example.test, New, Student\n",
            },
        )
        self.assertEqual(enrollment_response.status_code, 200)
        self.assertContains(enrollment_response, "1 accounts created")

        self.client.logout()
        student_login = self.client.post(
            reverse("login"),
            {"email": "new.student@example.test", "password": "ChangeMe"},
        )
        self.assertRedirects(
            student_login,
            reverse("student_dashboard"),
            fetch_redirect_response=False,
        )
        dashboard_response = self.client.get(reverse("student_dashboard"))
        self.assertEqual(dashboard_response.status_code, 200)
        for text in (
            "COMPSCI 361",
            "Software Engineering",
            "Lab 801",
            "11:30 AM–1:15 PM",
            "(Grace)",
            "Ada (Instructor)",
        ):
            with self.subTest(text=text):
                self.assertContains(dashboard_response, text)
