"""PB-17 unit tests for the database services in services.py (LLD Part 3)."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from ... import services
from ...models import Course, Enrollment, StaffAssignment


OLD_PASSWORD = "Old-pass-361!"


class PB17ServiceData(TestCase):
    """instructor teaches CS 361; other_instructor teaches CS 431.
    grace is in CS 361, ada is in CS 361 and CS 431, alan is only in CS 431."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        def account(email, role, first="", last=""):
            return User.objects.create_user(
                username=email, email=email, password=OLD_PASSWORD,
                first_name=first, last_name=last, role=role,
            )

        cls.instructor = account("instructor@example.test", User.Role.LECTURER, "Barbara", "Liskov")
        cls.other_instructor = account("other.instructor@example.test", User.Role.LECTURER, "Edsger", "Dijkstra")
        cls.ta = account("ta@example.test", User.Role.TA, "Katherine", "Johnson")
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

    def reload(self, user):
        return get_user_model().objects.get(pk=user.pk)

    def assert_unchanged(self, user):
        fresh = self.reload(user)
        self.assertEqual(
            (fresh.first_name, fresh.last_name, fresh.email, fresh.username),
            (user.first_name, user.last_name, user.email, user.username),
        )
        self.assertTrue(fresh.check_password(OLD_PASSWORD))


class OwnCourseStudentsTests(PB17ServiceData):
    """3.2 own_course_students(instructor, course=None)"""

    def test_returns_only_students_in_taught_courses(self):
        self.assertEqual(list(services.own_course_students(self.instructor)), [self.grace, self.ada])

    def test_student_in_two_taught_courses_appears_once(self):
        StaffAssignment.objects.filter(course=self.cs431).delete()
        StaffAssignment.objects.create(course=self.cs431, user=self.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        students = list(services.own_course_students(self.instructor))
        self.assertEqual(students.count(self.ada), 1)
        self.assertEqual(set(students), {self.ada, self.grace, self.alan})

    def test_ordered_by_last_name_then_first_name_then_email(self):
        User = get_user_model()
        extra = User.objects.create_user(
            username="aaron.hopper@example.test", email="aaron.hopper@example.test",
            password=OLD_PASSWORD, first_name="Aaron", last_name="Hopper", role=User.Role.STUDENT,
        )
        Enrollment.objects.create(course=self.cs361, student=extra)
        # Hopper, Aaron  <  Hopper, Grace  <  Lovelace, Ada
        self.assertEqual(list(services.own_course_students(self.instructor)), [extra, self.grace, self.ada])

    def test_course_filter_limits_to_one_taught_course(self):
        StaffAssignment.objects.filter(course=self.cs431).delete()
        StaffAssignment.objects.create(course=self.cs431, user=self.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        self.assertEqual(set(services.own_course_students(self.instructor, self.cs431)), {self.ada, self.alan})

    def test_filtering_by_a_course_they_do_not_teach_returns_nobody(self):
        self.assertEqual(list(services.own_course_students(self.instructor, self.cs431)), [])

    def test_staff_enrolled_by_mistake_are_not_listed(self):
        Enrollment.objects.create(course=self.cs361, student=self.ta)
        self.assertNotIn(self.ta, list(services.own_course_students(self.instructor)))

    def test_non_instructors_get_nobody(self):
        for account in (self.ta, self.grace):
            with self.subTest(account=account.email):
                self.assertEqual(list(services.own_course_students(account)), [])

    def test_inactive_instructor_gets_nobody(self):
        get_user_model().objects.filter(pk=self.instructor.pk).update(is_active=False)
        self.assertEqual(list(services.own_course_students(self.reload(self.instructor))), [])

    def test_admin_gets_all_student_accounts_including_unenrolled_students(self):
        admin = get_user_model().objects.create_user(
            username="admin@example.test", email="admin@example.test",
            password=OLD_PASSWORD, role=get_user_model().Role.ADMIN,
        )
        unenrolled = get_user_model().objects.create_user(
            username="unenrolled@example.test", email="unenrolled@example.test",
            password=OLD_PASSWORD, role=get_user_model().Role.STUDENT,
        )
        self.assertEqual(
            set(services.own_course_students(admin)),
            {self.grace, self.ada, self.alan, unenrolled},
        )

    def test_admin_can_filter_students_by_any_course(self):
        admin = get_user_model().objects.create_user(
            username="admin@example.test", email="admin@example.test",
            password=OLD_PASSWORD, role=get_user_model().Role.ADMIN,
        )
        self.assertEqual(
            set(services.own_course_students(admin, self.cs431)),
            {self.ada, self.alan},
        )

    def test_course_filter_limits_prefetched_enrollments(self):
        admin = get_user_model().objects.create_user(
            username="admin@example.test", email="admin@example.test",
            password=OLD_PASSWORD, role=get_user_model().Role.ADMIN,
        )
        ada = list(services.own_course_students(admin, self.cs431))[0]
        self.assertEqual(
            [enrollment.course for enrollment in ada.taught_enrollments],
            [self.cs431],
        )

    def test_invalid_course_filter_returns_nobody(self):
        self.assertEqual(list(services.own_course_students(self.instructor, False)), [])


class GetOwnCourseStudentTests(PB17ServiceData):
    """3.3 get_own_course_student(instructor, student_id, lock=False)"""

    def test_returns_a_student_in_a_taught_course(self):
        self.assertEqual(services.get_own_course_student(self.instructor, self.grace.pk), self.grace)

    def test_student_outside_taught_courses_is_denied(self):
        with self.assertRaises(PermissionDenied) as caught:
            services.get_own_course_student(self.instructor, self.alan.pk)
        self.assertEqual(str(caught.exception), services.MSG_NOT_YOUR_STUDENT)

    def test_missing_student_is_denied_the_same_way(self):
        with self.assertRaises(PermissionDenied) as caught:
            services.get_own_course_student(self.instructor, 999999)
        self.assertEqual(str(caught.exception), services.MSG_NOT_YOUR_STUDENT)

    def test_staff_account_is_denied_even_if_enrolled(self):
        Enrollment.objects.create(course=self.cs361, student=self.ta)
        with self.assertRaises(PermissionDenied):
            services.get_own_course_student(self.instructor, self.ta.pk)

    def test_lock_returns_the_same_student(self):
        self.assertEqual(services.get_own_course_student(self.instructor, self.grace.pk, lock=True), self.grace)

    def test_admin_can_get_any_student_account(self):
        admin = get_user_model().objects.create_user(
            username="admin@example.test", email="admin@example.test",
            password=OLD_PASSWORD, role=get_user_model().Role.ADMIN,
        )
        self.assertEqual(services.get_own_course_student(admin, self.alan.pk), self.alan)


class EmailInUseTests(PB17ServiceData):
    """3.4 email_in_use(email, exclude)"""

    def test_another_accounts_email_is_in_use(self):
        self.assertTrue(services.email_in_use("ada.lovelace@example.test", exclude=self.grace))

    def test_check_ignores_case_in_the_database(self):
        get_user_model().objects.filter(pk=self.ada.pk).update(email="Ada.Lovelace@Example.TEST")
        self.assertTrue(services.email_in_use("ada.lovelace@example.test", exclude=self.grace))

    def test_another_accounts_username_counts_as_in_use(self):
        get_user_model().objects.filter(pk=self.ada.pk).update(email="ada.other@example.test")
        self.assertTrue(services.email_in_use("ada.lovelace@example.test", exclude=self.grace))

    def test_the_students_own_email_is_not_in_use(self):
        self.assertFalse(services.email_in_use("grace.hopper@example.test", exclude=self.grace))

    def test_new_email_is_not_in_use(self):
        self.assertFalse(services.email_in_use("brand.new@example.test", exclude=self.grace))


class UpdateStudentTests(PB17ServiceData):
    """3.5 update_student(*, instructor, student_id, first_name, last_name, email)"""

    def update(self, student=None, instructor=None, **values):
        fields = {"first_name": "Grace", "last_name": "Hopper", "email": "grace.hopper@example.test", **values}
        return services.update_student(
            instructor=instructor or self.instructor, student_id=(student or self.grace).pk, **fields,
        )

    def test_saves_cleaned_names_and_email(self):
        result = self.update(first_name="  Gracie ", last_name=" Brewster  Hopper", email=" G.Hopper@Example.TEST ")
        self.assertEqual(result, self.grace)
        fresh = self.reload(self.grace)
        self.assertEqual(fresh.first_name, "Gracie")
        self.assertEqual(fresh.last_name, "Brewster Hopper")
        self.assertEqual(fresh.email, "g.hopper@example.test")

    def test_username_follows_the_email(self):
        self.update(email="g.hopper@example.test")
        self.assertEqual(self.reload(self.grace).username, "g.hopper@example.test")

    def test_password_role_and_active_status_are_not_touched(self):
        self.update(first_name="Gracie")
        fresh = self.reload(self.grace)
        self.assertTrue(fresh.check_password(OLD_PASSWORD))
        self.assertEqual(fresh.role, get_user_model().Role.STUDENT)
        self.assertTrue(fresh.is_active)

    def test_all_field_errors_are_reported_together(self):
        with self.assertRaises(ValidationError) as caught:
            self.update(first_name=" ", last_name="", email="not-an-email")
        self.assertEqual(
            sorted(caught.exception.messages),
            sorted(["First name is required.", "Last name is required.", services.MSG_EMAIL_INVALID]),
        )
        self.assert_unchanged(self.grace)

    def test_duplicate_email_is_rejected(self):
        with self.assertRaises(ValidationError) as caught:
            self.update(email="ADA.Lovelace@example.test")
        self.assertEqual(caught.exception.messages, [services.MSG_EMAIL_TAKEN])
        self.assert_unchanged(self.grace)

    def test_keeping_own_email_is_allowed(self):
        self.update(first_name="Gracie")
        self.assertEqual(self.reload(self.grace).first_name, "Gracie")

    def test_student_outside_taught_courses_is_denied(self):
        with self.assertRaises(PermissionDenied):
            self.update(student=self.alan, first_name="Changed", email="alan.turing@example.test")
        self.assert_unchanged(self.alan)

    def test_field_errors_are_reported_before_the_access_check(self):
        # Validation does not touch the database, so a bad form never reveals whether a student exists.
        with self.assertRaises(ValidationError):
            self.update(student=self.alan, first_name="")


class ResetStudentPasswordTests(PB17ServiceData):
    """3.6 reset_student_password(*, instructor, student_id, confirm)"""

    def reset(self, student=None, confirm=True):
        return services.reset_student_password(
            instructor=self.instructor, student_id=(student or self.grace).pk, confirm=confirm,
        )

    def test_returns_a_new_password_that_works(self):
        password = self.reset()
        fresh = self.reload(self.grace)
        self.assertTrue(fresh.check_password(password))
        self.assertFalse(fresh.check_password(OLD_PASSWORD))

    def test_plain_password_is_not_stored(self):
        password = self.reset()
        fresh = self.reload(self.grace)
        self.assertNotEqual(fresh.password, password)
        self.assertNotIn(password, fresh.password)

    def test_only_the_password_changes(self):
        self.reset()
        fresh = self.reload(self.grace)
        self.assertEqual(
            (fresh.first_name, fresh.last_name, fresh.email, fresh.username),
            (self.grace.first_name, self.grace.last_name, self.grace.email, self.grace.username),
        )

    def test_not_confirmed_changes_nothing(self):
        with self.assertRaises(ValidationError) as caught:
            self.reset(confirm=False)
        self.assertEqual(caught.exception.messages, [services.MSG_CONFIRM_RESET])
        self.assert_unchanged(self.grace)

    def test_student_outside_taught_courses_is_denied(self):
        with self.assertRaises(PermissionDenied):
            self.reset(student=self.alan)
        self.assert_unchanged(self.alan)
