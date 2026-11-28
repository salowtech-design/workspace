from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import CustomUser
from apps.accounts.permissions import PERM_TEAM_VIEW, PERM_USER_VIEW, has_permission, require_permission
from apps.directory import services
from apps.directory.models import Department, EmployeeProfile, ReportingRelationship, Team, TeamMembership
from apps.directory.selectors import (
    get_departments,
    get_direct_reports,
    org_tree,
    search_directory,
)


@login_required
@require_permission("accounts.user.view")
def directory_list_view(request):
    """Searchable company employee directory with privacy filters."""
    query = request.GET.get("q", "")
    dept_code = request.GET.get("dept", "")

    users = search_directory(request.user, query=query, department_code=dept_code)
    departments = get_departments()

    return render(
        request,
        "directory/list.html",
        {
            "users": users,
            "departments": departments,
            "query": query,
            "selected_dept": dept_code,
            "can_manage_org": request.user.role in (CustomUser.Role.SUPER_ADMIN, CustomUser.Role.ADMIN),
        },
    )


@login_required
@require_permission("accounts.user.view")
def employee_profile_view(request, employee_id: str):
    """Employee profile card with reporting line and team memberships."""
    target_user = get_object_or_404(
        CustomUser.objects.select_related("profile"),
        employee_id=employee_id.upper(),
    )
    is_privileged = request.user.role in (
        CustomUser.Role.SUPER_ADMIN,
        CustomUser.Role.ADMIN,
        CustomUser.Role.MANAGER,
    )
    direct_reports = (
        get_direct_reports(target_user) if target_user.role == CustomUser.Role.MANAGER else None
    )

    # Team names, departments and links are shown only to someone who may open team pages themselves.
    teams = (
        [
            m.team
            for m in TeamMembership.objects.filter(user=target_user)
            .select_related("team", "team__department")
            .order_by("team__name")
        ]
        if has_permission(request.user, PERM_TEAM_VIEW)
        else []
    )
    is_admin = request.user.role in (CustomUser.Role.SUPER_ADMIN, CustomUser.Role.ADMIN)
    live = (CustomUser.Status.ACTIVE, CustomUser.Status.ONBOARDING)
    # shown only for a person the org chart lists (active or onboarding) with a manager it lists: a suspended person's reporting line stays unseen
    rel = (
        ReportingRelationship.objects.filter(subordinate=target_user, manager__status__in=live).select_related("manager").first()
        if target_user.status in live
        else None
    )
    is_self = request.user.pk == target_user.pk
    profile = EmployeeProfile.objects.filter(user=target_user).first()
    location_unconfirmed = services.location_is_unconfirmed(profile, target_user)
    return render(
        request,
        "directory/profile.html",
        {
            "can_edit": is_self or is_admin,
            "can_edit_designation": is_admin,
            "profile_data": profile,
            "location_unconfirmed": location_unconfirmed,
            "manager": rel.manager if rel else None,  # the same fact the org chart already shows to everyone who can open the directory
            "is_admin": is_admin,
            "manager_choices": CustomUser.objects.filter(status__in=live).exclude(pk=target_user.pk).order_by("full_name", "employee_id") if is_admin else [],
            "teams": teams,
            "profile_user": target_user,
            "is_privileged": is_privileged,
            "direct_reports": direct_reports,
        },
    )


@login_required
@require_permission("accounts.user.view")
@require_POST
def assign_manager_view(request, employee_id: str):
    """An administrator sets who a person reports to. The rule is the service's own (administrators only, no loop, no self)."""
    target = get_object_or_404(CustomUser, employee_id=employee_id.upper())
    manager = CustomUser.objects.filter(employee_id=request.POST.get("manager", "").strip().upper()).first()
    if manager is None:
        messages.error(request, "Choose a person from the list.")
    else:
        try:
            services.assign_reporting_manager(manager, target, request.user)
            messages.success(request, f"{target.full_name} now reports to {manager.full_name}.")
        except PermissionDenied:
            messages.error(request, "Only administrators can change who a person reports to.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    return redirect("directory:profile", employee_id=target.employee_id)


@login_required
@require_permission("accounts.user.view")
@require_POST
def edit_profile_view(request, employee_id: str):
    """A person edits their own phone, emergency contact, bio and location; an administrator edits anyone's and the designation.
    Fields not sent are left alone. The rules are the service's."""
    target = get_object_or_404(CustomUser, employee_id=employee_id.upper())
    fields = ["phone", "emergency_contact", "bio", "location"]
    if request.user.role in (CustomUser.Role.SUPER_ADMIN, CustomUser.Role.ADMIN):
        fields.append("designation")
    data = {k: request.POST[k] for k in fields if k in request.POST}
    try:
        _, changed = services.save_employee_profile(target, data, request.user, confirm_location=request.POST.get("confirm_location") == "yes")
        messages.success(request, "Profile saved." if changed else "Nothing changed.")
    except PermissionDenied:
        messages.error(request, "You can edit only your own profile.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("directory:profile", employee_id=target.employee_id)


def _is_org_admin(user):
    return user.role in (CustomUser.Role.SUPER_ADMIN, CustomUser.Role.ADMIN)


@login_required
@require_permission("accounts.user.view")
def manage_org_view(request):
    """Administrators only: departments and teams, with the forms to create them."""
    if not _is_org_admin(request.user):
        raise Http404
    live = (CustomUser.Status.ACTIVE, CustomUser.Status.ONBOARDING)
    return render(
        request,
        "directory/manage.html",
        {
            "departments": get_departments(),
            "teams": Team.objects.select_related("department", "lead").order_by("department__name", "name"),
            "people": CustomUser.objects.filter(status__in=live, is_active=True).order_by("full_name", "employee_id"),
        },
    )


@login_required
@require_permission("accounts.user.view")
@require_POST
def create_department_view(request):
    if not _is_org_admin(request.user):
        raise Http404
    try:
        d = services.create_department(request.POST.get("code", ""), request.POST.get("name", ""), request.user)
        messages.success(request, f"Department {d.name} [{d.code}] created.")
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else "Only administrators can create departments.")
    return redirect("directory:manage")


@login_required
@require_permission("accounts.user.view")
@require_POST
def create_team_view(request):
    if not _is_org_admin(request.user):
        raise Http404
    dept = Department.objects.filter(code=request.POST.get("department", "").strip().upper()).first()
    lead = None
    raw = request.POST.get("lead", "").strip().upper()
    if raw:
        lead = CustomUser.objects.filter(employee_id=raw).first()
        if lead is None:
            messages.error(request, "Choose the team lead from the list or leave it empty.")
            return redirect("directory:manage")
    try:
        if dept is None:
            raise ValidationError("Choose a department from the list.")
        t = services.create_team(request.POST.get("code", ""), request.POST.get("name", ""), dept, lead, request.user)
        messages.success(request, f"Team {t.name} [{t.code}] created.")
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else "Only administrators can create teams.")
    return redirect("directory:manage")


@login_required
@require_permission("directory.team.view")
@require_POST
def add_team_member_view(request, team_code: str):
    """An administrator or manager adds a live person to a team (the service's rule)."""
    team = get_object_or_404(Team, code=team_code.upper())
    if request.user.role not in (CustomUser.Role.SUPER_ADMIN, CustomUser.Role.ADMIN, CustomUser.Role.MANAGER):
        # judged before any employee lookup, so the answer never depends on whether an ID exists
        messages.error(request, "Only administrators and managers can add team members.")
        return redirect("directory:team_detail", team_code=team.code)
    person = CustomUser.objects.filter(employee_id=request.POST.get("employee_id", "").strip().upper()).first()
    if person is None:
        messages.error(request, "Enter the employee ID of a person.")
    else:
        try:
            services.add_team_member(team, person, request.user)
            messages.success(request, f"{person.full_name} added to {team.name}.")
        except PermissionDenied:
            messages.error(request, "Only administrators and managers can add team members.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    return redirect("directory:team_detail", team_code=team.code)


@login_required
@require_permission("directory.team.view")
def team_detail_view(request, team_code: str):
    """Team detail view with member list."""
    team = get_object_or_404(
        Team.objects.select_related("lead", "department"),
        code=team_code.upper(),
    )
    memberships = team.memberships.select_related("user", "user__profile").all()

    return render(
        request,
        "directory/team_detail.html",
        {
            "team": team,
            "memberships": memberships,
            "can_open_profiles": has_permission(request.user, PERM_USER_VIEW),  # else plain IDs, no links
            "can_add_members": request.user.role in (CustomUser.Role.SUPER_ADMIN, CustomUser.Role.ADMIN, CustomUser.Role.MANAGER),
        },
    )


@login_required
@require_permission("accounts.user.view")
def org_chart_view(request):
    """Read-only reporting tree. Same fields as the directory list."""
    tree, truncated = org_tree(request.user)
    return render(request, "directory/org.html", {"tree": tree, "truncated": truncated})
