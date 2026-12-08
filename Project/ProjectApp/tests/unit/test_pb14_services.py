"""PB-14 unit tests: taught courses, the review queue and review_proposal."""
from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from ... import services
from ...models import Course, OfficeHour, StaffAssignment, TimeSlot

LINK = "https://uwm.zoom.us/j/123456789"


def make_user(name, role):
    return get_user_model().objects.create_user(username=f"{name}@example.test", email=f"{name}@example.test", role=role)


class PB14ServiceTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        Role = get_user_model().Role
        cls.prof = make_user("prof", Role.LECTURER)
        cls.other_prof = make_user("prof2", Role.LECTURER)
        cls.ta = make_user("ta", Role.TA)
        cls.cs361 = Course.objects.create(course_number="CS361", course_name="Software Engineering")
        cls.cs351 = Course.objects.create(course_number="CS351", course_name="Data Structures")
        cls.prof_cs361 = StaffAssignment.objects.create(course=cls.cs361, user=cls.prof, role=StaffAssignment.Role.INSTRUCTOR)
        StaffAssignment.objects.create(course=cls.cs351, user=cls.other_prof, role=StaffAssignment.Role.INSTRUCTOR)
        cls.ta_cs361 = StaffAssignment.objects.create(course=cls.cs361, user=cls.ta, role=StaffAssignment.Role.TA)
        cls.ta_cs351 = StaffAssignment.objects.create(course=cls.cs351, user=cls.ta, role=StaffAssignment.Role.TA)
        cls.day = timezone.now().astimezone(services.OFFICE_HOURS_TZ).date() + timedelta(days=14)

    def make_hour(self, start=time(13), end=time(14), status=OfficeHour.Status.PENDING, assignment=None, day=None):
        return OfficeHour.objects.create(
            assignment=assignment or self.ta_cs361, date=day or self.day, start_time=start, end_time=end,
            location="Online", meeting_url=LINK, status=status,
        )

    def review(self, hour, decision=services.APPROVE, note="", instructor=None, now=None):
        return services.review_proposal(
            instructor=instructor or self.prof, proposal_id=hour.pk, decision=decision, note=note, now=now,
        )


class TaughtCoursesTests(PB14ServiceTestBase):
    def test_instructor_teaches_their_courses(self):
        self.assertEqual(list(services.taught_courses(self.prof)), [self.cs361])

    def test_ta_teaches_nothing(self):
        self.assertFalse(services.taught_courses(self.ta).exists())

    def test_inactive_instructor_teaches_nothing(self):
        self.prof.is_active = False
        self.prof.save()
        self.assertFalse(services.taught_courses(self.prof).exists())


class ReviewQueueTests(PB14ServiceTestBase):
    def test_lists_only_pending_proposals_in_taught_courses(self):
        pending = self.make_hour()
        self.make_hour(start=time(15), end=time(16), status=OfficeHour.Status.APPROVED)
        self.make_hour(assignment=self.ta_cs351, day=self.day + timedelta(days=1))
        self.assertEqual(list(services.review_queue(self.prof)), [pending])

    def test_ordered_soonest_first(self):
        later = self.make_hour(day=self.day + timedelta(days=1))
        sooner = self.make_hour(start=time(9), end=time(10))
        self.assertEqual(list(services.review_queue(self.prof)), [sooner, later])

    def test_course_filter(self):
        StaffAssignment.objects.filter(course=self.cs351, role=StaffAssignment.Role.INSTRUCTOR).delete()
        StaffAssignment.objects.create(course=self.cs351, user=self.prof, role=StaffAssignment.Role.INSTRUCTOR)
        in_361 = self.make_hour()
        in_351 = self.make_hour(assignment=self.ta_cs351, day=self.day + timedelta(days=1))
        self.assertEqual(list(services.review_queue(self.prof, self.cs361)), [in_361])
        self.assertEqual(list(services.review_queue(self.prof, self.cs351)), [in_351])


class GetReviewableProposalTests(PB14ServiceTestBase):
    def test_proposal_in_a_taught_course_is_returned(self):
        hour = self.make_hour()
        self.assertEqual(services.get_reviewable_proposal(self.prof, hour.pk), hour)

    def test_other_course_and_missing_proposals_are_refused_the_same_way(self):
        other = self.make_hour(assignment=self.ta_cs351)
        for proposal_id in (other.pk, 999999):
            with self.subTest(proposal_id=proposal_id), self.assertRaises(PermissionDenied) as caught:
                services.get_reviewable_proposal(self.prof, proposal_id)
            self.assertEqual(str(caught.exception), services.MSG_NOT_YOUR_COURSE)


class ReviewProposalTests(PB14ServiceTestBase):
    def assertRejected(self, message, hour, **kwargs):
        with self.assertRaises(ValidationError) as caught:
            self.review(hour, **kwargs)
        self.assertIn(message, caught.exception.messages)
        hour.refresh_from_db()
        return hour

    def test_approve_marks_approved_and_records_the_review(self):
        hour = self.make_hour()
        now = timezone.now()
        self.review(hour, note="  See you there.  ", now=now)
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.APPROVED)
        self.assertEqual(hour.reviewer, self.prof)
        self.assertEqual(hour.reviewed_at, now)
        self.assertEqual(hour.review_note, "See you there.")

    def test_approve_creates_four_open_slots_for_one_hour(self):
        """AC4: 1:00-2:00 PM gives exactly four open 15-minute slots."""
        hour = self.make_hour(time(13), time(14))
        self.review(hour)
        slots = list(hour.slots.all())
        self.assertEqual([(s.start_time, s.end_time) for s in slots], [
            (time(13), time(13, 15)), (time(13, 15), time(13, 30)), (time(13, 30), time(13, 45)), (time(13, 45), time(14)),
        ])
        self.assertTrue(all(slot.is_open for slot in slots))

    def test_reject_marks_rejected_with_note_and_no_slots(self):
        hour = self.make_hour()
        self.review(hour, decision=services.REJECT, note="Please pick an afternoon slot.")
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.REJECTED)
        self.assertEqual(hour.reviewer, self.prof)
        self.assertEqual(hour.review_note, "Please pick an afternoon slot.")
        self.assertFalse(TimeSlot.objects.exists())

    def test_instructor_may_review_their_own_proposal(self):
        hour = self.make_hour(assignment=self.prof_cs361)
        self.review(hour)
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.APPROVED)

    def test_instructor_of_another_course_is_denied(self):
        """AC2: the proposal is not approved and access is denied."""
        hour = self.make_hour()
        with self.assertRaises(PermissionDenied):
            self.review(hour, instructor=self.other_prof)
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)

    def test_ta_is_denied(self):
        """AC5: a TA cannot approve, even for their own course."""
        hour = self.make_hour()
        with self.assertRaises(PermissionDenied):
            self.review(hour, instructor=self.ta)
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)

    def test_bad_decision_changes_nothing(self):
        hour = self.assertRejected(services.MSG_BAD_DECISION, self.make_hour(), decision="MAYBE")
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)

    def test_long_note_changes_nothing(self):
        hour = self.assertRejected(services.MSG_NOTE_TOO_LONG, self.make_hour(), note="x" * 1001)
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)

    def test_second_review_is_rejected(self):
        hour = self.make_hour()
        self.review(hour)
        hour = self.assertRejected(services.MSG_NOT_PENDING, hour, decision=services.REJECT)
        self.assertEqual(hour.status, OfficeHour.Status.APPROVED)
        self.assertEqual(hour.slots.count(), 4)

    def test_started_proposal_cannot_be_reviewed(self):
        hour = self.make_hour()
        now = datetime.combine(self.day, time(13), tzinfo=services.OFFICE_HOURS_TZ)
        hour = self.assertRejected(services.MSG_REVIEW_TOO_LATE, hour, now=now)
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)

    def test_proposer_who_can_no_longer_hold_office_hours_blocks_approval(self):
        hour = self.make_hour()
        self.ta.is_active = False
        self.ta.save()
        hour = self.assertRejected(services.MSG_OWNER_NOT_ASSIGNED, hour)
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)
        self.assertFalse(TimeSlot.objects.exists())

    def test_proposer_who_can_no_longer_hold_office_hours_can_still_be_rejected(self):
        hour = self.make_hour()
        self.ta.is_active = False
        self.ta.save()
        self.review(hour, decision=services.REJECT)
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.REJECTED)

    def test_new_conflict_blocks_approval(self):
        hour = self.make_hour(time(13), time(14))
        self.make_hour(time(13, 30), time(14, 30), status=OfficeHour.Status.SCHEDULED, assignment=self.ta_cs351)
        hour = self.assertRejected(services.MSG_CONFLICT_ON_APPROVAL, hour)
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)
        self.assertFalse(TimeSlot.objects.exists())

    def test_proposal_does_not_conflict_with_itself(self):
        hour = self.make_hour()
        self.review(hour)
        hour.refresh_from_db()
        self.assertEqual(hour.status, OfficeHour.Status.APPROVED)


class CreateSlotsTests(PB14ServiceTestBase):
    def test_duplicate_slots_are_refused_by_the_database(self):
        hour = self.make_hour(status=OfficeHour.Status.APPROVED)
        services.create_slots(hour)
        with self.assertRaises(IntegrityError), transaction.atomic():
            services.create_slots(hour)
        self.assertEqual(hour.slots.count(), 4)
