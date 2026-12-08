from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Availability, Course, OfficeHour, StaffAssignment, TimeSlot
from .roles import can_fill_staff_role, is_instructor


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


# ---------------------------------------------------------------------------
# PB-14: Approve proposed office hours
# ---------------------------------------------------------------------------
# An instructor reviews the Pending proposals for the courses they teach.
# Approving makes the office hours Approved and splits them into open
# 15-minute time slots; rejecting makes them Rejected with no slots.

APPROVE = "APPROVE"
REJECT = "REJECT"
REVIEW_NOTE_MAX_LENGTH = 1000
SLOT_LENGTH = timedelta(minutes=15)

MSG_BAD_DECISION = "Choose Approve or Reject."
MSG_NOT_PENDING = "This proposal has already been reviewed. Refresh the page to see its current status."
MSG_REVIEW_TOO_LATE = "This proposal's start time has passed, so it can no longer be reviewed."
MSG_NOTE_TOO_LONG = f"Review notes can be at most {REVIEW_NOTE_MAX_LENGTH:,} characters."
MSG_OWNER_NOT_ASSIGNED = "The proposer can no longer hold office hours for this course, so it cannot be approved."
MSG_CONFLICT_ON_APPROVAL = "This proposal now conflicts with the proposer's other office hours."
MSG_NOT_YOUR_COURSE = "You can only review office hours for courses you teach."


def validate_decision(decision):
    if decision not in (APPROVE, REJECT):
        raise ValidationError(MSG_BAD_DECISION)


def validate_review_note(note):
    """Return the note with surrounding spaces removed ("" for None)."""
    note = (note or "").strip()
    if len(note) > REVIEW_NOTE_MAX_LENGTH:
        raise ValidationError(MSG_NOTE_TOO_LONG)
    return note


def validate_is_pending(hour):
    if hour.status != OfficeHour.Status.PENDING:
        raise ValidationError(MSG_NOT_PENDING)


def validate_not_started(hour, now):
    start = datetime.combine(hour.date, hour.start_time, tzinfo=OFFICE_HOURS_TZ)
    if start <= now:
        raise ValidationError(MSG_REVIEW_TOO_LATE)


def slot_times(day, start_time, end_time):
    """Split an office hour into 15-minute (start, end) local wall-clock times.

    The steps are taken in UTC so a daylight saving change inside the office
    hour still gives real 15-minute slots.
    """
    start = datetime.combine(day, start_time, tzinfo=OFFICE_HOURS_TZ).astimezone(dt_timezone.utc)
    end = datetime.combine(day, end_time, tzinfo=OFFICE_HOURS_TZ).astimezone(dt_timezone.utc)
    if end <= start or (end - start) % SLOT_LENGTH:
        raise ValueError("Office hours must last a positive multiple of 15 minutes.")
    slots = []
    while start < end:
        local_start = start.astimezone(OFFICE_HOURS_TZ).time()
        local_end = (start + SLOT_LENGTH).astimezone(OFFICE_HOURS_TZ).time()
        slots.append((local_start, local_end))
        start += SLOT_LENGTH
    return slots


def taught_courses(instructor):
    """Courses the account teaches: an active instructor assigned to the course as its Instructor."""
    if not is_instructor(instructor):
        return Course.objects.none()
    return Course.objects.filter(
        staff_assignments__user=instructor, staff_assignments__role=StaffAssignment.Role.INSTRUCTOR,
    ).distinct().order_by("course_number")


def review_queue(instructor, course=None):
    """Pending proposals in the instructor's courses, soonest first."""
    hours = OfficeHour.objects.filter(
        status=OfficeHour.Status.PENDING, assignment__course__in=taught_courses(instructor),
    ).select_related("assignment__course", "assignment__user")
    if course is not None:
        hours = hours.filter(assignment__course=course)
    return hours.order_by("date", "start_time")


def get_reviewable_proposal(instructor, proposal_id):
    """The office hour with this id, if it is in a course the instructor teaches.

    A missing proposal is refused the same way, so the page does not reveal
    whether a proposal in someone else's course exists.
    """
    hour = OfficeHour.objects.filter(pk=proposal_id, assignment__course__in=taught_courses(instructor)).first()
    if hour is None:
        raise PermissionDenied(MSG_NOT_YOUR_COURSE)
    return hour


def review_proposal(*, instructor, proposal_id, decision, note, now=None):
    """Approve or reject one Pending proposal, all in one transaction.

    Locks the proposer's account row first (the same row PB-10 locks while
    proposing), then the proposal, so a new proposal and an approval for the
    same person cannot overlap.
    """
    now = now or timezone.now()
    validate_decision(decision)
    note = validate_review_note(note)
    with transaction.atomic():
        hour = get_reviewable_proposal(instructor, proposal_id)
        get_user_model().objects.select_for_update().get(pk=hour.assignment.user_id)
        hour = OfficeHour.objects.select_for_update().select_related("assignment__user", "assignment__course").get(pk=hour.pk)
        validate_is_pending(hour)
        validate_not_started(hour, now)
        if decision == APPROVE:
            return approve_proposal(hour, reviewer=instructor, note=note, now=now)
        return reject_proposal(hour, reviewer=instructor, note=note, now=now)


def approve_proposal(hour, *, reviewer, note, now):
    """Recheck what may have changed since the proposal was made, then approve it and create its slots."""
    assignment = hour.assignment
    if not can_fill_staff_role(assignment.user, assignment.role):
        raise ValidationError(MSG_OWNER_NOT_ASSIGNED)
    if find_conflicts(assignment.user, hour.date, hour.start_time, hour.end_time, exclude=hour):
        raise ValidationError(MSG_CONFLICT_ON_APPROVAL)
    hour.status = OfficeHour.Status.APPROVED
    hour.reviewer, hour.reviewed_at, hour.review_note = reviewer, now, note
    hour.save(update_fields=["status", "reviewer", "reviewed_at", "review_note"])
    create_slots(hour)
    return hour


def reject_proposal(hour, *, reviewer, note, now):
    """Reject the proposal. No rechecks: a rejected proposal never blocks time."""
    hour.status = OfficeHour.Status.REJECTED
    hour.reviewer, hour.reviewed_at, hour.review_note = reviewer, now, note
    hour.save(update_fields=["status", "reviewer", "reviewed_at", "review_note"])
    return hour


def create_slots(hour):
    """Create one open TimeSlot per 15-minute block of the office hour."""
    return TimeSlot.objects.bulk_create([
        TimeSlot(office_hour=hour, start_time=start, end_time=end, is_open=True)
        for start, end in slot_times(hour.date, hour.start_time, hour.end_time)
    ])
