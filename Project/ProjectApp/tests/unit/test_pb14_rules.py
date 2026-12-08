"""PB-14 unit tests: review rules and 15-minute slot times.

These need no database, so they use SimpleTestCase. Times are America/Chicago.
"""
from datetime import date, datetime, time

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from ... import services
from ...models import OfficeHour

DAY = date(2030, 7, 1)
NOW = datetime(2030, 7, 1, 9, 0, tzinfo=services.OFFICE_HOURS_TZ)


class RuleTestCase(SimpleTestCase):
    def assertRejected(self, message, func, *args):
        with self.assertRaises(ValidationError) as caught:
            func(*args)
        self.assertIn(message, caught.exception.messages)


class ValidateDecisionTests(RuleTestCase):
    def test_approve_and_reject_pass(self):
        services.validate_decision(services.APPROVE)
        services.validate_decision(services.REJECT)

    def test_anything_else_is_rejected(self):
        for decision in ("", None, "approve", "DELETE"):
            with self.subTest(decision=decision):
                self.assertRejected(services.MSG_BAD_DECISION, services.validate_decision, decision)


class ValidateReviewNoteTests(RuleTestCase):
    def test_note_is_trimmed(self):
        self.assertEqual(services.validate_review_note("  Looks good.  "), "Looks good.")

    def test_missing_note_becomes_empty(self):
        self.assertEqual(services.validate_review_note(None), "")
        self.assertEqual(services.validate_review_note("   "), "")

    def test_1000_characters_pass(self):
        self.assertEqual(len(services.validate_review_note("x" * 1000)), 1000)

    def test_1001_characters_are_rejected(self):
        self.assertRejected(services.MSG_NOTE_TOO_LONG, services.validate_review_note, "x" * 1001)


class ValidateIsPendingTests(RuleTestCase):
    def test_pending_passes(self):
        services.validate_is_pending(OfficeHour(status=OfficeHour.Status.PENDING))

    def test_reviewed_or_other_statuses_are_rejected(self):
        for status in (OfficeHour.Status.APPROVED, OfficeHour.Status.REJECTED, OfficeHour.Status.SCHEDULED, OfficeHour.Status.CANCELED):
            with self.subTest(status=status):
                self.assertRejected(services.MSG_NOT_PENDING, services.validate_is_pending, OfficeHour(status=status))


class ValidateNotStartedTests(RuleTestCase):
    def hour(self, start):
        return OfficeHour(date=DAY, start_time=start, end_time=time(17))

    def test_future_start_passes(self):
        services.validate_not_started(self.hour(time(13)), NOW)

    def test_start_exactly_now_or_earlier_is_rejected(self):
        for start in (time(9), time(8)):
            with self.subTest(start=start):
                self.assertRejected(services.MSG_REVIEW_TOO_LATE, services.validate_not_started, self.hour(start), NOW)


class SlotTimesTests(SimpleTestCase):
    def test_one_hour_gives_four_slots(self):
        """AC4: 1:00-2:00 PM gives exactly 1:00, 1:15, 1:30 and 1:45."""
        self.assertEqual(services.slot_times(DAY, time(13), time(14)), [
            (time(13, 0), time(13, 15)),
            (time(13, 15), time(13, 30)),
            (time(13, 30), time(13, 45)),
            (time(13, 45), time(14, 0)),
        ])

    def test_15_minutes_gives_one_slot(self):
        self.assertEqual(services.slot_times(DAY, time(9), time(9, 15)), [(time(9), time(9, 15))])

    def test_90_minutes_gives_six_slots(self):
        slots = services.slot_times(DAY, time(10, 30), time(12))
        self.assertEqual([start for start, _ in slots], [time(10, 30), time(10, 45), time(11), time(11, 15), time(11, 30), time(11, 45)])

    def test_slots_skip_the_missing_spring_forward_hour(self):
        # 1:00-4:00 AM on 2030-03-10 is only two real hours: 2:00-3:00 AM never happens.
        slots = services.slot_times(date(2030, 3, 10), time(1), time(4))
        self.assertEqual(len(slots), 8)
        self.assertEqual(slots[3], (time(1, 45), time(3, 0)))
        self.assertEqual(slots[4], (time(3, 0), time(3, 15)))

    def test_bad_lengths_raise_value_error(self):
        for start, end in ((time(13), time(13, 50)), (time(14), time(13)), (time(13), time(13))):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                services.slot_times(DAY, start, end)
