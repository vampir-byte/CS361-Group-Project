"""PB-10 acceptance tests: Propose office hours for my courses.

Driven through the pages with self.client, like a real user.
    P11 /office-hours/           URL name "my_office_hours"
    P12 /office-hours/propose/   URL name "propose_office_hours"
"""
from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from ... import services
from ...models import Course, OfficeHour, StaffAssignment

LINK = "https://uwm.zoom.us/j/123456789"


def make_user(name, role):
    User = get_user_model()
    return User.objects.create_user(username=f"{name}@example.test", email=f"{name}@example.test", role=role)


class PB10AcceptanceBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        Role = get_user_model().Role
        cls.ta = make_user("ta", Role.TA)
        cls.instructor = make_user("prof", Role.LECTURER)
        cls.student = make_user("student", Role.STUDENT)
        cls.admin = make_user("admin", Role.ADMIN)
        cls.cs361 = Course.objects.create(course_number="CS361", course_name="Software Engineering")
        cls.cs351 = Course.objects.create(course_number="CS351", course_name="Data Structures")
        cls.ta_cs361 = StaffAssignment.objects.create(course=cls.cs361, user=cls.ta, role=StaffAssignment.Role.TA)
        StaffAssignment.objects.create(course=cls.cs361, user=cls.instructor, role=StaffAssignment.Role.INSTRUCTOR)
        cls.propose_url = reverse("propose_office_hours")
        cls.list_url = reverse("my_office_hours")
        cls.day = timezone.now().astimezone(services.OFFICE_HOURS_TZ).date() + timedelta(days=14)

    def submit(self, start, end, course=None, link=LINK, day=None):
        """Fill in and submit the propose form as the logged-in user."""
        return self.client.post(self.propose_url, {
            "course": (course or self.cs361).pk,
            "date": (day or self.day).isoformat(),
            "start_time": start,
            "end_time": end,
            "meeting_url": link,
        }, follow=True)

    def assertNotAccepted(self, response, message):
        """The form came back with the message and nothing was saved."""
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain, [])
        self.assertFalse(OfficeHour.objects.exists())
        self.assertContains(response, message)


class ProposeOfficeHoursScenarios(PB10AcceptanceBase):
    def setUp(self):
        self.client.force_login(self.ta)

    def test_successfully_propose_office_hours(self):
        """AC1: a logged-in, assigned staff member submits valid office hours;
        they are stored as Pending and available for instructor approval."""
        response = self.submit("13:00", "14:00")

        self.assertRedirects(response, self.list_url)
        hour = OfficeHour.objects.get()
        self.assertEqual(hour.assignment, self.ta_cs361)
        self.assertEqual((hour.date, hour.start_time, hour.end_time), (self.day, time(13), time(14)))
        self.assertEqual(hour.meeting_url, LINK)
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)
        self.assertIsNone(hour.reviewer)
        self.assertContains(response, "Office hours submitted for approval.")
        self.assertContains(response, "Pending")
        self.assertContains(response, "CS361")

    def test_unassigned_course(self):
        """AC2: a course the staff member is not assigned to is not accepted."""
        response = self.submit("13:00", "14:00", course=self.cs351)
        self.assertNotAccepted(response, "Select a valid choice")

    def test_unassigned_course_is_not_offered(self):
        response = self.client.get(self.propose_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CS361")
        self.assertNotContains(response, "CS351")

    def test_conflicting_office_hours(self):
        """AC3: overlapping their existing office hours is not accepted, and they are told why."""
        OfficeHour.objects.create(
            assignment=self.ta_cs361, date=self.day, start_time=time(13), end_time=time(14),
            location="Online", meeting_url=LINK, status=OfficeHour.Status.APPROVED,
        )
        response = self.submit("13:30", "14:30")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(OfficeHour.objects.count(), 1)
        self.assertContains(response, services.MSG_CONFLICT)

    def test_end_time_before_or_equal_to_start_time(self):
        for end in ("12:00", "13:00"):
            with self.subTest(end=end):
                self.assertNotAccepted(self.submit("13:00", end), services.MSG_END_BEFORE_START)

    def test_proposal_in_the_past(self):
        yesterday = self.day - timedelta(days=30)
        self.assertNotAccepted(self.submit("13:00", "14:00", day=yesterday), services.MSG_IN_PAST)

    def test_length_not_a_multiple_of_15_minutes(self):
        self.assertNotAccepted(self.submit("13:00", "13:50"), services.MSG_NOT_MULTIPLE_OF_15)

    def test_times_not_on_a_quarter_hour(self):
        self.assertNotAccepted(self.submit("13:10", "14:10"), services.MSG_NOT_QUARTER_HOUR)

    def test_missing_or_bad_meeting_link(self):
        for link in ("", "http://uwm.zoom.us/j/123", "uwm.zoom.us/j/123", "https://meet.google.com/abc-defg-hij"):
            with self.subTest(link=link):
                self.assertNotAccepted(self.submit("13:00", "14:00", link=link), services.MSG_BAD_LINK)

    def test_zoom_and_teams_links_are_accepted(self):
        links = ("https://uwm.zoom.us/j/123456789", "https://teams.microsoft.com/l/meetup-join/abc")
        for i, link in enumerate(links):
            with self.subTest(link=link):
                response = self.submit("13:00", "14:00", link=link, day=self.day + timedelta(days=i))
                self.assertRedirects(response, self.list_url)
                self.assertTrue(OfficeHour.objects.filter(meeting_url=link).exists())

    def test_entered_values_are_kept_after_an_error(self):
        response = self.submit("13:10", "14:10")
        self.assertContains(response, LINK)
        self.assertContains(response, "13:10")


class MyOfficeHoursPage(PB10AcceptanceBase):
    def setUp(self):
        self.client.force_login(self.ta)

    def test_empty_list_shows_a_message(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You haven't proposed any office hours yet.")

    def test_lists_only_my_office_hours_with_status_and_review_note(self):
        OfficeHour.objects.create(
            assignment=self.ta_cs361, date=self.day, start_time=time(13), end_time=time(14), location="Online",
            meeting_url=LINK, status=OfficeHour.Status.REJECTED, review_note="Please pick an afternoon slot.",
        )
        OfficeHour.objects.create(
            assignment=self.instructor.course_staff_assignments.get(), date=self.day, start_time=time(9),
            end_time=time(10), location="Online", meeting_url="https://zoom.us/j/999", status=OfficeHour.Status.PENDING,
        )
        response = self.client.get(self.list_url)
        self.assertContains(response, "Rejected")
        self.assertContains(response, "Please pick an afternoon slot.")
        self.assertNotContains(response, "https://zoom.us/j/999")

    def test_page_links_to_the_propose_form(self):
        self.assertContains(self.client.get(self.list_url), self.propose_url)

    def test_staff_without_courses_cannot_propose(self):
        self.client.force_login(make_user("lonely", get_user_model().Role.TA))
        response = self.client.get(self.list_url)
        self.assertContains(response, "not assigned to any courses")
        self.assertNotContains(response, self.propose_url)

    def test_dashboards_link_to_my_office_hours(self):
        for user, url in ((self.ta, reverse("ta_dashboard")), (self.instructor, reverse("lecturer_dashboard"))):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                self.assertContains(self.client.get(url), self.list_url)


class ProposeOfficeHoursAccess(PB10AcceptanceBase):
    def test_instructor_can_propose(self):
        self.client.force_login(self.instructor)
        self.assertEqual(self.client.get(self.propose_url).status_code, 200)
        self.assertRedirects(self.submit("13:00", "14:00"), self.list_url)
        self.assertTrue(OfficeHour.objects.filter(assignment__user=self.instructor).exists())

    def test_student_and_administrator_are_denied(self):
        for user in (self.student, self.admin):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                for url in (self.propose_url, self.list_url):
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 403)
                    self.assertContains(response, "Only instructors and TAs can propose office hours.", status_code=403)
                self.assertEqual(self.submit("13:00", "14:00").status_code, 403)
        self.assertFalse(OfficeHour.objects.exists())

    def test_inactive_staff_is_denied(self):
        self.ta.is_active = False
        self.ta.save()
        self.client.force_login(self.ta)
        self.assertNotEqual(self.client.get(self.propose_url).status_code, 200)
        self.submit("13:00", "14:00")
        self.assertFalse(OfficeHour.objects.exists())

    def test_anonymous_user_is_redirected_to_login(self):
        for url in (self.propose_url, self.list_url):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith(reverse("login")))
        self.client.post(self.propose_url, {"course": self.cs361.pk})
        self.assertFalse(OfficeHour.objects.exists())
