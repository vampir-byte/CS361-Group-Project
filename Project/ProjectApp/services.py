import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q

from .access import is_admin, manageable_courses, taught_courses
from .models import Course, Enrollment, Section, StaffAssignment
from .roles import INSTRUCTOR, can_fill_staff_role, is_administrator, is_active_staff


def _save_section(course, values, staff):
    if staff is None or not is_active_staff(staff):
        raise ValidationError({"staff": "The selected staff account is no longer available."})
    section = Section(course=course, **(values | {"staff": staff}))
    section.full_clean()
    section.save()
    return section


@transaction.atomic
def create_course(*, course_type, course_number, course_name, lecturer, sections):
    """Create the course, lecturer assignment, and any sections as one transaction."""
    if not course_type.strip():
        raise ValidationError({"course_type": "A subject code is required."})
    staff_ids = {lecturer.pk, *(values["staff"].pk for values in sections)}
    current_users = {
        user.pk: user for user in
        get_user_model().objects.select_for_update().filter(pk__in=staff_ids).order_by("pk")
    }
    current_lecturer = current_users.get(lecturer.pk)
    if current_lecturer is None or not can_fill_staff_role(current_lecturer, INSTRUCTOR):
        raise ValidationError({"lecturer": "The selected lecturer is no longer available."})

    course = Course(course_type=course_type, course_number=course_number, course_name=course_name)
    course.full_clean()
    course.save()
    StaffAssignment.objects.create(course=course, user=current_lecturer, role=INSTRUCTOR)
    for values in sections:
        _save_section(course, values, current_users.get(values["staff"].pk))
    return course


@transaction.atomic
def add_section(*, course_id, values):
    """Add a section to an existing course, rechecking the selected staff account."""
    course = Course.objects.select_for_update().get(pk=course_id)
    staff = get_user_model().objects.select_for_update().filter(pk=values["staff"].pk).first()
    return _save_section(course, values, staff)


@transaction.atomic
def delete_course(course_id):
    """Cascade only from the selected course, preserving all user accounts."""
    course = Course.objects.select_for_update().get(pk=course_id)
    course.delete()


# ---------------------------------------------------------------------------
# PB-17: instructor edits students
# ---------------------------------------------------------------------------

MSG_NAME_REQUIRED = "{label} is required."
MSG_NAME_TOO_LONG = "{label} can be at most 150 characters."
MSG_EMAIL_REQUIRED = "Email is required."
MSG_EMAIL_INVALID = "Enter a valid email address."
MSG_EMAIL_TAKEN = "Another account already uses this email."
MSG_CONFIRM_RESET = "Check the box to confirm the password reset."
MSG_NOT_YOUR_STUDENT = "You can only manage students in the courses you teach."
MSG_STUDENT_UPDATED = "Student account updated."
MSG_PASSWORD_SHOWN_ONCE = "Give this password to the student privately. It will not be shown again."

NAME_MAX_LENGTH = 150
EMAIL_MAX_LENGTH = 254
PASSWORD_LENGTH = 16
PASSWORD_TRIES = 5
# Letters and digits without look-alikes (0/O, 1/l/I), so the student can type it.
PASSWORD_ALPHABET = "".join(
    c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789" if c not in "0O1lI"
)


def normalize_legal_name(value, label):
    """Trim a first or last name and collapse inner spaces; it must not be blank or too long."""
    name = " ".join((value or "").split())
    if not name:
        raise ValidationError(MSG_NAME_REQUIRED.format(label=label))
    if len(name) > NAME_MAX_LENGTH:
        raise ValidationError(MSG_NAME_TOO_LONG.format(label=label))
    return name


def normalize_email(value):
    """Trim and lowercase an email and check its format."""
    email = (value or "").strip().lower()
    if not email:
        raise ValidationError(MSG_EMAIL_REQUIRED)
    if len(email) > EMAIL_MAX_LENGTH:
        raise ValidationError(MSG_EMAIL_INVALID)
    try:
        validate_email(email)
    except ValidationError:
        raise ValidationError(MSG_EMAIL_INVALID) from None
    return email


def validate_reset_confirmed(confirm):
    if not confirm:
        raise ValidationError(MSG_CONFIRM_RESET)


def generate_password(student):
    """A random password that passes the project's password validators for this student."""
    for _ in range(PASSWORD_TRIES):
        password = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH))
        try:
            validate_password(password, student)
        except ValidationError:
            continue
        return password
    raise RuntimeError("Could not generate a valid password.")


def _student_ids_in(courses):
    return Enrollment.objects.filter(course__in=courses).values("student")


def own_course_students(instructor, course=None):
    """Students manageable by the account, optionally filtered to one course.

    Lecturers see students in their courses; admins see all student accounts.
    Each student gets `taught_enrollments` for the manager's course scope.
    """
    User = get_user_model()
    if course is False:
        return User.objects.none()
    admin = is_admin(instructor)
    courses = manageable_courses(instructor)
    scoped_courses = courses
    if course is not None:
        scoped_courses = courses.filter(pk=course.pk)
    students = User.objects.filter(role=User.Role.STUDENT)
    if not admin or course is not None:
        students = students.filter(pk__in=_student_ids_in(scoped_courses))
    return students.order_by("last_name", "first_name", "email").prefetch_related(
        Prefetch(
            "course_enrollments",
            queryset=Enrollment.objects.filter(course__in=scoped_courses)
            .select_related("course")
            .order_by("course__course_type", "course__course_number"),
            to_attr="taught_enrollments",
        )
    )


def get_own_course_student(instructor, student_id, lock=False):
    """The student, within the manager's course scope or any student for admins.

    A missing student is refused the same way, so the page does not reveal which accounts exist.
    """
    User = get_user_model()
    rows = User.objects.filter(pk=student_id, role=User.Role.STUDENT)
    if not is_admin(instructor):
        rows = rows.filter(pk__in=_student_ids_in(taught_courses(instructor)))
    if lock:
        rows = rows.select_for_update()
    student = rows.first()
    if student is None:
        raise PermissionDenied(MSG_NOT_YOUR_STUDENT)
    return student


def email_in_use(email, exclude):
    """True if another account uses this email as its email or username (ignoring case)."""
    return (
        get_user_model().objects.exclude(pk=exclude.pk)
        .filter(Q(email__iexact=email) | Q(username__iexact=email))
        .exists()
    )


def update_student(*, instructor, student_id, first_name, last_name, email):
    """Save a student's names and email (the username always follows the email)."""
    cleaned, errors = {}, {}
    for field, value, check in (
        ("first_name", first_name, lambda v: normalize_legal_name(v, "First name")),
        ("last_name", last_name, lambda v: normalize_legal_name(v, "Last name")),
        ("email", email, normalize_email),
    ):
        try:
            cleaned[field] = check(value)
        except ValidationError as error:
            errors[field] = error.messages
    if errors:
        raise ValidationError(errors)

    with transaction.atomic():
        student = get_own_course_student(instructor, student_id, lock=True)
        if email_in_use(cleaned["email"], exclude=student):
            raise ValidationError({"email": MSG_EMAIL_TAKEN})
        student.first_name = cleaned["first_name"]
        student.last_name = cleaned["last_name"]
        student.email = student.username = cleaned["email"]
        try:
            with transaction.atomic():
                student.save(update_fields=["first_name", "last_name", "email", "username"])
        except IntegrityError:
            raise ValidationError({"email": MSG_EMAIL_TAKEN}) from None
    return student


def reset_student_password(*, instructor, student_id, confirm):
    """Give the student a new generated password and return it so it can be shown once.

    Changing the hash also logs the student out of any open session.
    """
    validate_reset_confirmed(confirm)
    with transaction.atomic():
        student = get_own_course_student(instructor, student_id, lock=True)
        password = generate_password(student)
        student.set_password(password)
        student.save(update_fields=["password"])
    return password


DEFAULT_STUDENT_PASSWORD = "ChangeMe"


def get_visible_courses(user):
    """Return the courses a user may enroll students into.

    Administrators and superusers see every course; lecturers only see the
    courses they are assigned to as instructor.
    """
    if is_administrator(user):
        return Course.objects.all()
    return Course.objects.filter(
        pk__in=StaffAssignment.objects.filter(user=user).values("course"),
    )


def parse_student_data(raw_text):
    """Split pasted text into (line_number, raw_line) records.

    Blank and whitespace-only lines are ignored. Line numbers are 1-based so
    validation errors can point the instructor back at the exact paste line.
    """
    records = []
    for index, line in enumerate(raw_text.splitlines(), start=1):
        if not line.strip():
            continue
        records.append((index, line))
    return records


def validate_student_record(fields):
    """Validate one parsed student record.

    Expects exactly three comma-separated values and returns the trimmed,
    normalized (email, first_name, last_name) tuple or raises ValidationError.
    """
    if len(fields) != 3:
        raise ValidationError("Expected 3 comma-separated values: email, first name, last name.")
    email = fields[0].strip().lower()
    first_name = fields[1].strip()
    last_name = fields[2].strip()

    local, separator, domain = email.partition("@")
    if not separator or not local or not domain or "." not in domain:
        raise ValidationError("Email is missing or malformed.")
    if not first_name:
        raise ValidationError("First name is blank.")
    if not last_name:
        raise ValidationError("Last name is blank.")
    return email, first_name, last_name


def get_or_create_student(email, first_name, last_name):
    """Find an existing account by email or create a new student account.

    Returns (user, created). Existing accounts are returned untouched; new
    accounts are created with the student role and a default password.
    """
    User = get_user_model()
    user = User.objects.filter(email__iexact=email).first()
    if user is not None:
        return user, False
    user = User.objects.create_user(
        username=email,
        email=email,
        first_name=first_name,
        last_name=last_name,
        role=User.Role.STUDENT,
        password=DEFAULT_STUDENT_PASSWORD,
    )
    return user, True


def enroll_student(user, course, sections):
    """Link a student to a course and its sections without duplication.

    Re-running this for the same student/course updates the section list
    instead of creating a second enrollment or dropping existing sections.
    """
    enrollment, _ = Enrollment.objects.get_or_create(course=course, student=user)
    if sections:
        enrollment.sections.add(*sections)
    return enrollment


@transaction.atomic
def bulk_create_or_update_students(course, sections, records):
    """Process every valid record as a single transaction.

    Validation failures are collected per line so one bad record does not
    block the rest, but an unexpected database error rolls back the whole
    batch. Returns a summary dict with created/updated/enrollments/errors.
    """
    summary = {"created": 0, "updated": 0, "enrollments": 0, "errors": []}
    for line_number, raw_line in records:
        try:
            email, first_name, last_name = validate_student_record(raw_line.split(","))
            user, was_created = get_or_create_student(email, first_name, last_name)
            enroll_student(user, course, sections)
        except ValidationError as error:
            summary["errors"].append(f"Line {line_number}: {error.messages[0]}")
            continue
        summary["enrollments"] += 1
        if was_created:
            summary["created"] += 1
        else:
            summary["updated"] += 1
    return summary


# ---------------------------------------------------------------------------
# Student dashboard: the courses a student is enrolled in
# ---------------------------------------------------------------------------

MSG_NO_ENROLLMENTS = "You are not enrolled in any courses yet."


def student_courses(student):
    """The student's own enrollments, ordered by course code.

    Each enrollment comes with its course, the student's sections (with their
    staff) and the course staff (instructor first, then TAs, as `staff_list`),
    so the dashboard needs a fixed number of queries however many courses there are.
    Anyone who is not an active student gets no enrollments.
    """
    if not (
        getattr(student, "is_authenticated", False)
        and student.is_active
        and getattr(student, "role", None) == get_user_model().Role.STUDENT
    ):
        return Enrollment.objects.none()
    return (
        Enrollment.objects.filter(student=student)
        .select_related("course")
        .prefetch_related(
            Prefetch("sections", queryset=Section.objects.select_related("staff").order_by("section_number")),
            Prefetch(
                "course__staff_assignments",
                queryset=StaffAssignment.objects.select_related("user").order_by(
                    "role", "user__last_name", "user__first_name", "user__email"
                ),
                to_attr="staff_list",
            ),
        )
        .order_by("course__course_type", "course__course_number")
    )
