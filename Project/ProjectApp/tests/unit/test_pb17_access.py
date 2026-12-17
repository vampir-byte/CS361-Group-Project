"""PB-17 unit tests for the shared instructor access module, ProjectApp/access.py (LLD 3.1, 5.2, 5.3)."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.views import View

from ... import access
from ...models import Course, StaffAssignment


class AccessData(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        def account(email, role):
            return User.objects.create_user(username=email, email=email, password="Old-pass-361!", role=role)

        cls.instructor = account("instructor@example.test", User.Role.LECTURER)
        cls.lecturer_without_courses = account("idle@example.test", User.Role.LECTURER)
        cls.ta = account("ta@example.test", User.Role.TA)
        cls.student = account("student@example.test", User.Role.STUDENT)
        cls.admin = account("admin@example.test", User.Role.ADMIN)

        cls.cs431 = Course.objects.create(course_type="COMPSCI", course_number="431", course_name="Programming Languages")
        cls.cs361 = Course.objects.create(course_type="COMPSCI", course_number="361", course_name="Software Engineering")
        cls.cs535 = Course.objects.create(course_type="COMPSCI", course_number="535", course_name="Algorithms")
        StaffAssignment.objects.create(course=cls.cs431, user=cls.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        StaffAssignment.objects.create(course=cls.cs361, user=cls.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        StaffAssignment.objects.create(course=cls.cs361, user=cls.ta, role=StaffAssignment.Role.TA)

    def deactivate(self, user):
        get_user_model().objects.filter(pk=user.pk).update(is_active=False)
        return get_user_model().objects.get(pk=user.pk)


class IsInstructorTests(AccessData):
    """5.2 is_instructor(user)"""

    def test_active_lecturer_is_an_instructor(self):
        self.assertTrue(access.is_instructor(self.instructor))

    def test_lecturer_without_courses_still_has_the_role(self):
        self.assertTrue(access.is_instructor(self.lecturer_without_courses))

    def test_other_roles_are_not_instructors(self):
        for user in (self.ta, self.student, self.admin):
            with self.subTest(role=user.role):
                self.assertFalse(access.is_instructor(user))

    def test_inactive_lecturer_is_not_an_instructor(self):
        self.assertFalse(access.is_instructor(self.deactivate(self.instructor)))

    def test_anonymous_user_is_not_an_instructor(self):
        self.assertFalse(access.is_instructor(AnonymousUser()))


class CanManageStudentsTests(AccessData):
    def test_active_lecturers_and_admins_can_manage_students(self):
        for user in (self.instructor, self.admin):
            with self.subTest(role=user.role):
                self.assertTrue(access.can_manage_students(user))

    def test_other_roles_inactive_users_and_anonymous_users_cannot_manage_students(self):
        inactive_admin = self.deactivate(self.admin)
        for user in (self.ta, self.student, inactive_admin, AnonymousUser()):
            with self.subTest(user=str(user)):
                self.assertFalse(access.can_manage_students(user))


class TaughtCoursesTests(AccessData):
    """3.1 taught_courses(instructor)"""

    def test_returns_instructor_courses_ordered_by_number(self):
        self.assertEqual(list(access.taught_courses(self.instructor)), [self.cs361, self.cs431])

    def test_ta_assignment_does_not_count_as_teaching(self):
        self.assertEqual(list(access.taught_courses(self.ta)), [])

    def test_lecturer_without_assignments_teaches_nothing(self):
        self.assertEqual(list(access.taught_courses(self.lecturer_without_courses)), [])

    def test_inactive_instructor_teaches_nothing(self):
        self.assertEqual(list(access.taught_courses(self.deactivate(self.instructor))), [])

    def test_other_roles_teach_nothing(self):
        for user in (self.student, self.admin, AnonymousUser()):
            with self.subTest(user=str(user)):
                self.assertEqual(list(access.taught_courses(user)), [])

    def test_returns_a_queryset_that_can_be_filtered(self):
        self.assertEqual(list(access.taught_courses(self.instructor).filter(pk=self.cs431.pk)), [self.cs431])


class InstructorRequiredMixinTests(AccessData):
    """5.3 InstructorRequiredMixin"""

    class SampleView(access.InstructorRequiredMixin, View):
        permission_denied_message = "Only instructors can see this sample page."

        def get(self, request):
            return HttpResponse("sample page")

    def call(self, user):
        request = RequestFactory().get("/sample/")
        request.user = user
        return self.SampleView.as_view()(request)

    def test_instructor_reaches_the_view(self):
        response = self.call(self.instructor)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"sample page")

    def test_other_roles_get_403_with_the_views_message(self):
        for user in (self.ta, self.student, self.admin):
            with self.subTest(role=user.role):
                response = self.call(user)
                self.assertEqual(response.status_code, 403)
                self.assertIn(b"Only instructors can see this sample page.", response.content)

    def test_inactive_instructor_is_refused(self):
        response = self.call(self.deactivate(self.instructor))
        self.assertIn(response.status_code, (302, 403))
        self.assertNotEqual(response.content, b"sample page")

    def test_anonymous_user_is_sent_to_login(self):
        response = self.call(AnonymousUser())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("login")))
