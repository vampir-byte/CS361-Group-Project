from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Availability, Course, OfficeHour, StaffAssignment
from .roles import can_fill_staff_role


@transaction.atomic
def create_course(*, course_number, course_name, staff):
    """Persist the complete course or roll back every related write.

    staff contains (user, role, availability dictionaries) for three positions.
    Recheck current accounts/roles inside the transaction, after form validation.
    """
    roles = [role for _, role, _ in staff]
    if roles.count(StaffAssignment.Role.INSTRUCTOR) != 1 or roles.count(StaffAssignment.Role.TA) != 2 or len(staff) != 3:
        raise ValidationError("Exactly one instructor and two TAs are required.")
    ids = [user.pk for user, _, _ in staff]
    if len(set(ids)) != 3:
        raise ValidationError("All three staff assignments must be different people.")
    current_users = {
        user.pk: user for user in get_user_model().objects.select_for_update().filter(pk__in=ids, is_active=True)
    }
    course = Course(course_number=course_number, course_name=course_name)
    course.full_clean()
    course.save()
    for user, role, ranges in staff:
        current = current_users.get(user.pk)
        if current is None or not can_fill_staff_role(current, role):
            raise ValidationError(f"The selected {role} account is no longer available. Correct the staff selection.")
        if not ranges:
            raise ValidationError(f"Provide at least one available time range for {current}.")
        assignment = StaffAssignment(course=course, user=current, role=role)
        assignment.full_clean()
        assignment.save()
        for values in ranges:
            availability = Availability(assignment=assignment, **values)
            availability.full_clean()
            availability.save()
    return course


@transaction.atomic
def delete_course(course_id):
    """Cascade only from the selected course, preserving all user accounts."""
    course = Course.objects.select_for_update().get(pk=course_id)
    course.delete()


# ---------------------------------------------------------------------------
# PB-10: Propose office hours for my courses
# ---------------------------------------------------------------------------
# Office hours are stored as a date plus start and end wall-clock times, like
# Availability. Those times are America/Chicago local times.

OFFICE_HOURS_TZ = ZoneInfo("America/Chicago")
OFFICE_HOURS_TZ_LABEL = "Central Time (America/Chicago)"
OFFICE_HOURS_LOCATION = "Online"

MSG_END_BEFORE_START = "End time must be later than start time."
MSG_IN_PAST = "Office hours must start in the future."
MSG_NOT_MULTIPLE_OF_15 = "Office hours must last a multiple of 15 minutes."
MSG_NOT_QUARTER_HOUR = "Start and end times must be on the quarter hour (:00, :15, :30 or :45)."
MSG_AMBIGUOUS_TIME = (
    "This local time is ambiguous or does not exist because of a daylight saving change. Choose another time."
)
MSG_BAD_LINK = "Enter an HTTPS Microsoft Teams or Zoom meeting link."
MSG_NOT_ASSIGNED = "You are not assigned to this course."
MSG_CONFLICT = "These times conflict with your existing office hours."

ZOOM_HOST = "zoom.us"
TEAMS_HOSTS = ("teams.microsoft.com", "teams.live.com")


def to_aware_local(day, t):
    """Combine a form date and time into an America/Chicago datetime.

    Rejects times that happen twice (fall back) or not at all (spring forward):
    for those, the two possible UTC offsets differ.
    """
    naive = datetime.combine(day, t)
    first = naive.replace(tzinfo=OFFICE_HOURS_TZ, fold=0)
    second = naive.replace(tzinfo=OFFICE_HOURS_TZ, fold=1)
    if first.utcoffset() != second.utcoffset():
        raise ValidationError(MSG_AMBIGUOUS_TIME)
    return first


def validate_end_after_start(start, end):
    if end <= start:
        raise ValidationError(MSG_END_BEFORE_START)


def validate_in_future(start, now):
    if start <= now:
        raise ValidationError(MSG_IN_PAST)


def validate_length_multiple_of_15(start, end):
    """Skipped when end <= start; validate_end_after_start reports that."""
    if end <= start:
        return
    length = end.astimezone(dt_timezone.utc) - start.astimezone(dt_timezone.utc)
    if length % timedelta(minutes=15):
        raise ValidationError(MSG_NOT_MULTIPLE_OF_15)


def validate_quarter_hour(start, end):
    for value in (start, end):
        local = value.astimezone(OFFICE_HOURS_TZ)
        if local.minute not in (0, 15, 30, 45) or local.second or local.microsecond:
            raise ValidationError(MSG_NOT_QUARTER_HOUR)


def validate_meeting_url(url):
    """Accept only HTTPS links whose whole host name is Zoom or Microsoft Teams."""
    if url is None or not url.strip():
        raise ValidationError(MSG_BAD_LINK)
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        raise ValidationError(MSG_BAD_LINK)
    if parts.scheme.lower() != "https" or parts.username or parts.password:
        raise ValidationError(MSG_BAD_LINK)
    if not (host == ZOOM_HOST or host.endswith("." + ZOOM_HOST) or host in TEAMS_HOSTS):
        raise ValidationError(MSG_BAD_LINK)


def assigned_courses(staff):
    """Courses the staff member is assigned to, each once, ordered by course number."""
    return Course.objects.filter(staff_assignments__user=staff).distinct().order_by("course_number")


def validate_assigned(staff, course):
    """Return the staff member's assignment to the course, or raise MSG_NOT_ASSIGNED."""
    assignment = StaffAssignment.objects.filter(user=staff, course=course).first()
    if assignment is None:
        raise ValidationError(MSG_NOT_ASSIGNED)
    return assignment


def find_conflicts(staff, day, start_time, end_time, exclude=None):
    """The staff member's office hours, in any of their courses, that overlap the given time.

    Ranges are half-open, so back-to-back office hours (one ends when the next
    starts) do not conflict. Pending, approved and scheduled office hours block
    time; rejected and canceled ones do not.
    """
    hours = OfficeHour.objects.filter(
        assignment__user=staff,
        date=day,
        status__in=OfficeHour.BLOCKING_STATUSES,
        start_time__lt=end_time,
        end_time__gt=start_time,
    )
    if exclude is not None:
        hours = hours.exclude(pk=exclude.pk)
    return list(hours.order_by("start_time"))


def create_proposal(*, staff, course, day, start_time, end_time, url, now=None):
    """Validate a proposal and save it as a Pending office hour.

    All rule problems are collected and raised together in one ValidationError.
    The conflict check and the save run in one transaction with the staff
    member's account row locked, so two proposals submitted at once cannot
    both pass the conflict check.
    """
    now = now or timezone.now()
    errors = []

    def check(rule, *args):
        try:
            return rule(*args)
        except ValidationError as error:
            errors.extend(error.messages)

    start = check(to_aware_local, day, start_time)
    end = check(to_aware_local, day, end_time)
    if start is not None and end is not None:
        check(validate_end_after_start, start, end)
        check(validate_in_future, start, now)
        check(validate_length_multiple_of_15, start, end)
        check(validate_quarter_hour, start, end)
    check(validate_meeting_url, url)
    check(validate_assigned, staff, course)
    if errors:
        raise ValidationError(list(dict.fromkeys(errors)))

    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=staff.pk)
        assignment = validate_assigned(staff, course)  # recheck while locked
        if find_conflicts(staff, day, start_time, end_time):
            raise ValidationError(MSG_CONFLICT)
        hour = OfficeHour(
            assignment=assignment,
            date=day,
            start_time=start_time,
            end_time=end_time,
            location=OFFICE_HOURS_LOCATION,
            meeting_url=url.strip(),
            status=OfficeHour.Status.PENDING,
        )
        hour.full_clean()
        hour.save()
    return hour
