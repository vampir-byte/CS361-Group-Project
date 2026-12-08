"""PB-10 unit tests: course assignment, conflicts and create_proposal."""
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from ... import services
from ...models import Course, OfficeHour, StaffAssignment

LINK = "https://uwm.zoom.us/j/123456789"


def future_day(days=14):
    """A date at least `days` from today in Chicago, so tests never fall in the past."""
    return timezone.now().astimezone(services.OFFICE_HOURS_TZ).date() + timedelta(days=days)


def make_user(name, role):
    User = get_user_model()
    return User.objects.create_user(username=f"{name}@example.test", email=f"{name}@example.test", role=role)


class PB10ServiceTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.ta = make_user("ta", User.Role.TA)
        cls.other_ta = make_user("ta2", User.Role.TA)
        cls.cs361 = Course.objects.create(course_number="CS361", course_name="Software Engineering")
        cls.cs351 = Course.objects.create(course_number="CS351", course_name="Data Structures")
        cls.ta_cs361 = StaffAssignment.objects.create(course=cls.cs361, user=cls.ta, role=StaffAssignment.Role.TA)
        cls.other_ta_cs361 = StaffAssignment.objects.create(course=cls.cs361, user=cls.other_ta, role=StaffAssignment.Role.TA)
        cls.day = future_day()

    def propose(self, start, end, **overrides):
        args = {"staff": self.ta, "course": self.cs361, "day": self.day, "start_time": start, "end_time": end, "url": LINK}
        args.update(overrides)
        return services.create_proposal(**args)

    def make_hour(self, start, end, status, assignment=None, day=None):
        """Insert an OfficeHour directly, skipping the rules (test setup only)."""
        return OfficeHour.objects.create(
            assignment=assignment or self.ta_cs361, date=day or self.day, start_time=start, end_time=end,
            location="Online", meeting_url=LINK, status=status,
        )


class AssignedCoursesTests(PB10ServiceTestBase):
    def test_lists_only_assigned_courses(self):
        self.assertEqual(list(services.assigned_courses(self.ta)), [self.cs361])

    def test_courses_are_ordered_by_number(self):
        StaffAssignment.objects.create(course=self.cs351, user=self.ta, role=StaffAssignment.Role.TA)
        self.assertEqual(list(services.assigned_courses(self.ta)), [self.cs351, self.cs361])

    def test_unassigned_staff_has_no_courses(self):
        nobody = make_user("new", get_user_model().Role.TA)
        self.assertFalse(services.assigned_courses(nobody).exists())


class ValidateAssignedTests(PB10ServiceTestBase):
    def test_assigned_course_returns_the_assignment(self):
        self.assertEqual(services.validate_assigned(self.ta, self.cs361), self.ta_cs361)

    def test_unassigned_course_is_rejected(self):
        with self.assertRaises(ValidationError) as caught:
            services.validate_assigned(self.ta, self.cs351)
        self.assertIn(services.MSG_NOT_ASSIGNED, caught.exception.messages)


class FindConflictsTests(PB10ServiceTestBase):
    def conflicts(self, start, end, staff=None, exclude=None):
        return services.find_conflicts(staff or self.ta, self.day, start, end, exclude=exclude)

    def test_no_office_hours_means_no_conflicts(self):
        self.assertEqual(self.conflicts(time(13), time(14)), [])

    def test_overlap_with_blocking_statuses_is_a_conflict(self):
        for status in (OfficeHour.Status.PENDING, OfficeHour.Status.APPROVED, OfficeHour.Status.SCHEDULED):
            with self.subTest(status=status):
                hour = self.make_hour(time(13), time(14), status)
                self.assertEqual(self.conflicts(time(13, 30), time(14, 30)), [hour])
                hour.delete()

    def test_rejected_and_canceled_hours_do_not_block_time(self):
        self.make_hour(time(13), time(14), OfficeHour.Status.REJECTED)
        self.make_hour(time(13), time(14), OfficeHour.Status.CANCELED)
        self.assertEqual(self.conflicts(time(13), time(14)), [])

    def test_proposal_inside_or_around_existing_hours_is_a_conflict(self):
        self.make_hour(time(12), time(16), OfficeHour.Status.APPROVED)
        self.assertEqual(len(self.conflicts(time(13), time(14))), 1)
        self.assertEqual(len(self.conflicts(time(11), time(17))), 1)

    def test_back_to_back_is_not_a_conflict(self):
        self.make_hour(time(13), time(14), OfficeHour.Status.APPROVED)
        self.assertEqual(self.conflicts(time(12), time(13)), [])
        self.assertEqual(self.conflicts(time(14), time(15)), [])

    def test_overlap_in_a_different_course_is_a_conflict(self):
        other = StaffAssignment.objects.create(course=self.cs351, user=self.ta, role=StaffAssignment.Role.TA)
        self.make_hour(time(13), time(14), OfficeHour.Status.APPROVED, assignment=other)
        self.assertEqual(len(self.conflicts(time(13), time(14))), 1)

    def test_another_staff_members_hours_are_not_a_conflict(self):
        self.make_hour(time(13), time(14), OfficeHour.Status.APPROVED, assignment=self.other_ta_cs361)
        self.assertEqual(self.conflicts(time(13), time(14)), [])

    def test_same_time_on_another_day_is_not_a_conflict(self):
        self.make_hour(time(13), time(14), OfficeHour.Status.APPROVED, day=self.day + timedelta(days=1))
        self.assertEqual(self.conflicts(time(13), time(14)), [])

    def test_exclude_leaves_out_one_office_hour(self):
        hour = self.make_hour(time(13), time(14), OfficeHour.Status.PENDING)
        self.assertEqual(self.conflicts(time(13), time(14), exclude=hour), [])


class CreateProposalTests(PB10ServiceTestBase):
    def assertRejected(self, message, start=time(13), end=time(14), **overrides):
        with self.assertRaises(ValidationError) as caught:
            self.propose(start, end, **overrides)
        self.assertIn(message, caught.exception.messages)
        return caught.exception

    def test_valid_proposal_saved_as_pending(self):
        hour = self.propose(time(13), time(14))

        hour.refresh_from_db()
        self.assertEqual(OfficeHour.objects.count(), 1)
        self.assertEqual(hour.status, OfficeHour.Status.PENDING)
        self.assertEqual(hour.assignment, self.ta_cs361)
        self.assertEqual((hour.date, hour.start_time, hour.end_time), (self.day, time(13), time(14)))
        self.assertEqual(hour.meeting_url, LINK)
        self.assertEqual(hour.location, services.OFFICE_HOURS_LOCATION)

    def test_new_proposal_has_no_review_yet(self):
        hour = self.propose(time(13), time(14))
        self.assertIsNone(hour.reviewer)
        self.assertIsNone(hour.reviewed_at)
        self.assertEqual(hour.review_note, "")

    def test_link_is_saved_without_surrounding_spaces(self):
        hour = self.propose(time(13), time(14), url=f"  {LINK}  ")
        self.assertEqual(hour.meeting_url, LINK)

    def test_45_minute_proposal_is_accepted(self):
        hour = self.propose(time(13), time(13, 45))
        self.assertEqual(hour.end_time, time(13, 45))

    def test_back_to_back_proposals_are_accepted(self):
        self.propose(time(13), time(14))
        self.propose(time(14), time(15))
        self.assertEqual(OfficeHour.objects.count(), 2)

    def test_unassigned_course_is_rejected(self):
        self.assertRejected(services.MSG_NOT_ASSIGNED, course=self.cs351)
        self.assertFalse(OfficeHour.objects.exists())

    def test_end_before_start_is_rejected(self):
        self.assertRejected(services.MSG_END_BEFORE_START, start=time(14), end=time(13))
        self.assertFalse(OfficeHour.objects.exists())

    def test_past_start_is_rejected_using_the_now_parameter(self):
        now = datetime.combine(self.day, time(13, 30), tzinfo=services.OFFICE_HOURS_TZ)
        self.assertRejected(services.MSG_IN_PAST, now=now)
        self.assertFalse(OfficeHour.objects.exists())

    def test_50_minutes_is_rejected(self):
        self.assertRejected(services.MSG_NOT_MULTIPLE_OF_15, end=time(13, 50))
        self.assertFalse(OfficeHour.objects.exists())

    def test_1_10_pm_start_is_rejected(self):
        self.assertRejected(services.MSG_NOT_QUARTER_HOUR, start=time(13, 10), end=time(14, 10))
        self.assertFalse(OfficeHour.objects.exists())

    def test_bad_link_is_rejected(self):
        self.assertRejected(services.MSG_BAD_LINK, url="https://meet.google.com/abc-defg-hij")
        self.assertFalse(OfficeHour.objects.exists())

    def test_ambiguous_daylight_saving_time_is_rejected(self):
        now = datetime(2030, 1, 1, tzinfo=services.OFFICE_HOURS_TZ)
        self.assertRejected(services.MSG_AMBIGUOUS_TIME, day=date(2030, 11, 3), start=time(1), end=time(1, 30), now=now)
        self.assertFalse(OfficeHour.objects.exists())

    def test_all_problems_are_reported_together(self):
        # 1:00-1:50 breaks the 15-minute length and quarter-hour rules; the link is bad too.
        error = self.assertRejected(services.MSG_NOT_MULTIPLE_OF_15, end=time(13, 50), url="")
        self.assertIn(services.MSG_NOT_QUARTER_HOUR, error.messages)
        self.assertIn(services.MSG_BAD_LINK, error.messages)

    def test_conflict_is_rejected_and_nothing_new_is_saved(self):
        self.propose(time(13), time(14))
        self.assertRejected(services.MSG_CONFLICT, start=time(13, 30), end=time(14, 30))
        self.assertEqual(OfficeHour.objects.count(), 1)

    def test_duplicate_proposal_is_rejected(self):
        self.propose(time(13), time(14))
        self.assertRejected(services.MSG_CONFLICT)
        self.assertEqual(OfficeHour.objects.count(), 1)

    def test_overlapping_a_rejected_proposal_is_allowed(self):
        self.make_hour(time(13), time(14), OfficeHour.Status.REJECTED)
        self.propose(time(13), time(14))
        self.assertEqual(OfficeHour.objects.count(), 2)
