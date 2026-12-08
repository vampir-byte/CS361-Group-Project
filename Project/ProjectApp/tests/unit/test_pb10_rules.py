"""PB-10 unit tests: time and meeting-link rules.

These rules are plain functions in services.py and need no database, so they
use SimpleTestCase. Times are America/Chicago local times.
"""
from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from ... import services


def at(hour, minute=0, second=0, day=1):
    """An aware America/Chicago datetime on 2030-07-<day>."""
    return datetime(2030, 7, day, hour, minute, second, tzinfo=services.OFFICE_HOURS_TZ)


NOW = at(9)  # a fixed "current time" so tests never depend on the real clock


class RuleTestCase(SimpleTestCase):
    def assertRejected(self, message, func, *args):
        with self.assertRaises(ValidationError) as caught:
            func(*args)
        self.assertIn(message, caught.exception.messages)


class ToAwareLocalTests(RuleTestCase):
    def test_normal_time_is_combined_in_chicago(self):
        value = services.to_aware_local(date(2030, 7, 1), time(13, 0))
        self.assertEqual(value, at(13))
        self.assertEqual(value.utcoffset(), timedelta(hours=-5))  # CDT

    def test_repeated_fall_back_hour_is_rejected(self):
        # 1:30 AM happens twice on 2030-11-03 when clocks fall back.
        self.assertRejected(services.MSG_AMBIGUOUS_TIME, services.to_aware_local, date(2030, 11, 3), time(1, 30))

    def test_skipped_spring_forward_hour_is_rejected(self):
        # 2:30 AM never happens on 2030-03-10 when clocks spring forward.
        self.assertRejected(services.MSG_AMBIGUOUS_TIME, services.to_aware_local, date(2030, 3, 10), time(2, 30))

    def test_time_after_the_change_passes(self):
        services.to_aware_local(date(2030, 3, 10), time(3, 0))


class EndAfterStartTests(RuleTestCase):
    def test_end_after_start_passes(self):
        services.validate_end_after_start(at(13), at(14))

    def test_end_before_start_is_rejected(self):
        self.assertRejected(services.MSG_END_BEFORE_START, services.validate_end_after_start, at(14), at(13))

    def test_end_equal_to_start_is_rejected(self):
        self.assertRejected(services.MSG_END_BEFORE_START, services.validate_end_after_start, at(13), at(13))


class InFutureTests(RuleTestCase):
    def test_future_start_passes(self):
        services.validate_in_future(at(13), NOW)

    def test_past_start_is_rejected(self):
        self.assertRejected(services.MSG_IN_PAST, services.validate_in_future, at(8), NOW)

    def test_start_exactly_now_is_rejected(self):
        self.assertRejected(services.MSG_IN_PAST, services.validate_in_future, NOW, NOW)

    def test_yesterday_is_rejected(self):
        self.assertRejected(services.MSG_IN_PAST, services.validate_in_future, NOW - timedelta(days=1), NOW)


class LengthMultipleOf15Tests(RuleTestCase):
    def test_accepted_lengths(self):
        for end in (at(13, 15), at(13, 45), at(15)):
            with self.subTest(end=end):
                services.validate_length_multiple_of_15(at(13), end)

    def test_50_minutes_is_rejected(self):
        self.assertRejected(services.MSG_NOT_MULTIPLE_OF_15, services.validate_length_multiple_of_15, at(13), at(13, 50))

    def test_10_minutes_is_rejected(self):
        self.assertRejected(services.MSG_NOT_MULTIPLE_OF_15, services.validate_length_multiple_of_15, at(13), at(13, 10))

    def test_reversed_times_are_left_to_the_end_after_start_rule(self):
        services.validate_length_multiple_of_15(at(14), at(13, 50))


class QuarterHourTests(RuleTestCase):
    def test_all_quarter_hours_pass(self):
        for minute in (0, 15, 30, 45):
            with self.subTest(minute=minute):
                services.validate_quarter_hour(at(13, minute), at(15, minute))

    def test_start_at_1_10_pm_is_rejected(self):
        self.assertRejected(services.MSG_NOT_QUARTER_HOUR, services.validate_quarter_hour, at(13, 10), at(14, 10))

    def test_end_off_the_quarter_hour_is_rejected(self):
        self.assertRejected(services.MSG_NOT_QUARTER_HOUR, services.validate_quarter_hour, at(13), at(13, 50))

    def test_seconds_are_rejected(self):
        self.assertRejected(services.MSG_NOT_QUARTER_HOUR, services.validate_quarter_hour, at(13, 0, 30), at(14))


class MeetingUrlTests(RuleTestCase):
    def test_accepted_links(self):
        for url in (
            "https://zoom.us/j/123456789",
            "https://uwm.zoom.us/j/123456789",
            "https://UWM.Zoom.us/j/123456789",
            "  https://uwm.zoom.us/j/123456789  ",
            "https://teams.microsoft.com/l/meetup-join/abc",
            "https://teams.live.com/meet/123",
        ):
            with self.subTest(url=url):
                services.validate_meeting_url(url)

    def test_missing_link_is_rejected(self):
        for url in ("", "   ", None):
            with self.subTest(url=url):
                self.assertRejected(services.MSG_BAD_LINK, services.validate_meeting_url, url)

    def test_link_without_https_is_rejected(self):
        for url in ("http://uwm.zoom.us/j/123", "uwm.zoom.us/j/123", "ftp://zoom.us/j/123"):
            with self.subTest(url=url):
                self.assertRejected(services.MSG_BAD_LINK, services.validate_meeting_url, url)

    def test_other_meeting_services_are_rejected(self):
        for url in ("https://meet.google.com/abc-defg-hij", "https://example.com/meeting", "https://webex.com/meet/123"):
            with self.subTest(url=url):
                self.assertRejected(services.MSG_BAD_LINK, services.validate_meeting_url, url)

    def test_lookalike_hosts_are_rejected(self):
        for url in (
            "https://zoom.us.evil.com/j/123",
            "https://notzoom.us/j/123",
            "https://evil.com/zoom.us",
            "https://teams.microsoft.com.evil.com/meet",
            "https://fakezoom.us@evil.com/j/123",
            "https://user:pass@uwm.zoom.us/j/123",
            "https://[not-a-host/j/123",
        ):
            with self.subTest(url=url):
                self.assertRejected(services.MSG_BAD_LINK, services.validate_meeting_url, url)
