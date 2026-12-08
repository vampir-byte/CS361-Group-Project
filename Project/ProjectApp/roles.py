from accounts.models import User


INSTRUCTOR = "Instructor"
TA = "TA"
STAFF_ACCOUNT_ROLES = {
    INSTRUCTOR: User.Role.LECTURER,
    TA: User.Role.TA,
}


def is_administrator(user):
    return user.is_authenticated and user.is_active and (
        user.is_superuser or user.role == User.Role.ADMIN
    )


def can_fill_staff_role(user, assignment_role):
    account_role = STAFF_ACCOUNT_ROLES.get(assignment_role)
    return account_role is not None and user.is_active and user.role == account_role


def is_office_hours_staff(user):
    """PB-10: active instructors (lecturer accounts) and TAs may propose office hours."""
    return user.is_authenticated and user.is_active and user.role in (User.Role.LECTURER, User.Role.TA)


def is_instructor(user):
    """PB-14: only active instructors (lecturer accounts) review office hours."""
    return user.is_authenticated and user.is_active and user.role == User.Role.LECTURER
