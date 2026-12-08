"""PB-14 acceptance tests: Approve proposed office hours.

Driven through the pages with self.client, like a real user.
    P13 /office-hours/review/   URL name "review_office_hours"
    P11 /office-hours/          URL name "my_office_hours" (PB-10; shows the result)
"""
from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from ... import services
from ...models import Course, OfficeHour, StaffAssignment, TimeSlot

LINK = "https://uwm.zoom.us/j/123456789"


def make_user(name, role, **extra):
    return get_user_model().objects.create_user(username=f"{name}@example.test", email=f"{name}@example.test", role=role, **extra)


class PB14AcceptanceBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        Role = get_user_model().Role
        cls.prof = make_user("prof", Role.LECTURER, first_name="Ada", last_name="Lovelace")
        cls.other_prof = make_user("prof2", Role.LECTURER)
        cls.ta = make_user("ta", Role.TA, first_name="Grace", last_name="Hopper")
        cls.student = make_user("student", Role.STUDENT)
        cls.admin = make_user("admin", Role.ADMIN)
        cls.cs361 = Course.objects.create(course_number="CS361", course_name="Software Engineering")
        cls.cs351 = Course.objects.create(course_number="CS351", course_name="Data Structures")
        StaffAssignment.objects.create(course=cls.cs361, user=cls.prof, role=StaffAssignment.Role.INSTRUCTOR)
        StaffAssignment.objects.create(course=cls.cs351, user=cls.other_prof, role=StaffAssignment.Role.INSTRUCTOR)
        cls.ta_cs361 = StaffAssignment.objects.create(course=cls.cs361, user=cls.ta, role=StaffAssignment.Role.TA)
        cls.ta_cs351 = StaffAssignment.objects.create(course=cls.cs351, user=cls.ta, role=StaffAssignment.Role.TA)
        cls.review_url = reverse("review_office_hours")
        cls.day = timezone.now().astimezone(services.OFFICE_HOURS_TZ).date() + timedelta(days=14)

    def setUp(self):
        self.proposal = OfficeHour.objects.create(
            assignment=self.ta_cs361, date=self.day, start_time=time(13), end_time=time(14),
            location="Online", meeting_url=LINK, status=OfficeHour.Status.PENDING,
        )

    def decide(self, decision, note="", proposal=None, url=None):
        return self.client.post(url or self.review_url, {
            "proposal_id": (proposal or self.proposal).pk, "decision": decision, "review_note": note,
        }, follow=True)

    def assertStillPending(self):
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, OfficeHour.Status.PENDING)
        self.assertIsNone(self.proposal.reviewer)
        self.assertFalse(TimeSlot.objects.exists())


class ApproveOfficeHoursScenarios(PB14AcceptanceBase):
    def test_approve_office_hours(self):
        """AC1: the instructor approves a proposal for their course; it is marked
        Approved and can be booked in 15-minute blocks."""
        self.client.force_login(self.prof)
        page = self.client.get(self.review_url)
        self.assertContains(page, "CS361")
        self.assertContains(page, "Grace Hopper")

        response = self.decide(services.APPROVE)

        self.assertRedirects(response, self.review_url)
        self.assertContains(response, "Approved CS361 office hours")
        self.assertContains(response, "4 time slots created.")
        self.assertContains(response, "No proposals are waiting for review.")
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, OfficeHour.Status.APPROVED)
        self.assertEqual(self.proposal.reviewer, self.prof)
        self.assertTrue(self.proposal.slots.filter(is_open=True).exists())

    def test_unauthorized_approval(self):
        """AC2: an instructor who does not teach the course is denied and the proposal is unchanged."""
        self.client.force_login(self.other_prof)
        self.assertNotContains(self.client.get(self.review_url), LINK)

        response = self.decide(services.APPROVE)

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, services.MSG_NOT_YOUR_COURSE, status_code=403)
        self.assertStillPending()

    def test_reject_office_hours(self):
        """AC3: the instructor rejects with a note; no slots are created and the
        proposer sees the rejection and the note on My office hours."""
        self.client.force_login(self.prof)
        response = self.decide(services.REJECT, note="Please pick an afternoon slot.")

        self.assertRedirects(response, self.review_url)
        self.assertContains(response, "Rejected CS361 office hours")
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, OfficeHour.Status.REJECTED)
        self.assertFalse(TimeSlot.objects.exists())

        self.client.force_login(self.ta)
        mine = self.client.get(reverse("my_office_hours"))
        self.assertContains(mine, "Rejected")
        self.assertContains(mine, "Please pick an afternoon slot.")

    def test_correct_number_of_time_slots(self):
        """AC4: approving 1:00-2:00 PM creates exactly four open slots: 1:00, 1:15, 1:30, 1:45."""
        self.client.force_login(self.prof)
        self.decide(services.APPROVE)
        slots = TimeSlot.objects.filter(office_hour=self.proposal)
        self.assertEqual([s.start_time for s in slots], [time(13), time(13, 15), time(13, 30), time(13, 45)])
        self.assertEqual([s.end_time for s in slots], [time(13, 15), time(13, 30), time(13, 45), time(14)])
        self.assertTrue(all(s.is_open for s in slots))

    def test_ta_cannot_approve(self):
        """AC5: a TA cannot open the review page or approve; the proposal stays Pending."""
        self.client.force_login(self.ta)
        page = self.client.get(self.review_url)
        self.assertEqual(page.status_code, 403)
        self.assertContains(page, "Only instructors can review office hours.", status_code=403)
        self.assertEqual(self.decide(services.APPROVE).status_code, 403)
        self.assertStillPending()


class ReviewPageBehavior(PB14AcceptanceBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.prof)

    def test_approved_proposal_shows_on_my_office_hours(self):
        self.decide(services.APPROVE, note="See you there.")
        self.client.force_login(self.ta)
        mine = self.client.get(reverse("my_office_hours"))
        self.assertContains(mine, "Approved")
        self.assertContains(mine, "See you there.")

    def test_second_review_shows_an_error_and_changes_nothing(self):
        self.decide(services.APPROVE)
        response = self.decide(services.REJECT)
        self.assertEqual(response.redirect_chain, [])
        self.assertContains(response, services.MSG_NOT_PENDING)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.status, OfficeHour.Status.APPROVED)

    def test_too_long_note_is_kept_with_an_error(self):
        note = "x" * 1001
        response = self.decide(services.REJECT, note=note)
        self.assertContains(response, services.MSG_NOTE_TOO_LONG.replace("'", "&#x27;"))
        self.assertContains(response, note)
        self.assertStillPending()

    def test_missing_decision_shows_an_error(self):
        response = self.decide("")
        self.assertContains(response, services.MSG_BAD_DECISION)
        self.assertStillPending()

    def test_course_filter_and_redirect_keep_the_filter(self):
        StaffAssignment.objects.filter(course=self.cs351, role=StaffAssignment.Role.INSTRUCTOR).delete()
        StaffAssignment.objects.create(course=self.cs351, user=self.prof, role=StaffAssignment.Role.INSTRUCTOR)
        other = OfficeHour.objects.create(
            assignment=self.ta_cs351, date=self.day + timedelta(days=1), start_time=time(9), end_time=time(10),
            location="Online", meeting_url="https://zoom.us/j/351", status=OfficeHour.Status.PENDING,
        )
        filtered_url = f"{self.review_url}?course={self.cs351.pk}"
        page = self.client.get(filtered_url)
        self.assertContains(page, "https://zoom.us/j/351")
        self.assertNotContains(page, LINK)

        response = self.decide(services.APPROVE, proposal=other, url=filtered_url)
        self.assertRedirects(response, filtered_url)

    def test_filter_only_offers_taught_courses(self):
        page = self.client.get(self.review_url)
        self.assertContains(page, "CS361 — Software Engineering")
        self.assertNotContains(page, "CS351")

    def test_lecturer_dashboard_links_to_review(self):
        self.assertContains(self.client.get(reverse("lecturer_dashboard")), self.review_url)


class ReviewAccess(PB14AcceptanceBase):
    def test_student_and_administrator_are_denied(self):
        for user in (self.student, self.admin):
            with self.subTest(role=user.role):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.review_url).status_code, 403)
                self.assertEqual(self.decide(services.APPROVE).status_code, 403)
        self.assertStillPending()

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(self.review_url)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("login")))
        self.client.post(self.review_url, {"proposal_id": self.proposal.pk, "decision": services.APPROVE})
        self.assertStillPending()
