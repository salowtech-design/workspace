import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.core.models import AuditLog
from apps.directory import services
from apps.directory.models import Department, Team, TeamMembership
from tests.unit.test_directory import _emp

HOST = "app.salowtech.com"


def _c(u):
    c = Client(HTTP_HOST=HOST)
    c.force_login(u)
    return c


@pytest.fixture
def people(db):
    return (
        _emp("TU-ADM", "Admin Person", CustomUser.Role.ADMIN),
        _emp("TU-BOSS", "Boss Person", CustomUser.Role.MANAGER),
        _emp("TU-EMP", "Worker Person"),
        _emp("TU-GONE", "Gone Person", status=CustomUser.Status.SUSPENDED),
    )


def test_admin_creates_department_and_team_with_a_lead_and_non_admins_get_404(people):
    admin, boss, emp, gone = people
    manage = reverse("directory:manage")
    assert _c(admin).get(manage).status_code == 200
    for who in (boss, emp):
        assert _c(who).get(manage).status_code == 404
        assert _c(who).post(reverse("directory:create_department"), {"code": "X1", "name": "X"}).status_code == 404
    assert Department.objects.count() == 0
    r = _c(admin).post(reverse("directory:create_department"), {"code": " eng ", "name": " Engineering "}, follow=True)
    assert b"Department Engineering [ENG] created." in r.content and Department.objects.get().code == "ENG"
    r = _c(admin).post(reverse("directory:create_department"), {"code": "ENG", "name": "Dup"}, follow=True)
    assert b"A department with code ENG already exists." in r.content and Department.objects.count() == 1
    for bad, msg in (({"code": "a b", "name": "n"}, b"Department code must be"), ({"code": "OK", "name": "  "}, b"Give the department a name"), ({"code": "OK", "name": "x" * 129}, b"up to 128")):
        assert msg in _c(admin).post(reverse("directory:create_department"), bad, follow=True).content
    team_url = reverse("directory:create_team")
    r = _c(admin).post(team_url, {"code": "core", "name": "Core", "department": "eng", "lead": "tu-boss"}, follow=True)
    assert b"Team Core [CORE] created." in r.content
    t = Team.objects.get()
    assert (t.code, t.department.code, t.lead_id) == ("CORE", "ENG", boss.pk)
    # the same person cannot lead a second team; a suspended person cannot lead; an unknown department or lead is refused
    r = _c(admin).post(team_url, {"code": "T2", "name": "T2", "department": "ENG", "lead": "TU-BOSS"}, follow=True)
    assert b"already leads another team" in r.content
    assert b"must be an active person" in _c(admin).post(team_url, {"code": "T3", "name": "T3", "department": "ENG", "lead": "TU-GONE"}, follow=True).content
    assert b"Choose a department from the list." in _c(admin).post(team_url, {"code": "T4", "name": "T4", "department": "NOPE"}, follow=True).content
    assert b"Choose the team lead from the list" in _c(admin).post(team_url, {"code": "T4", "name": "T4", "department": "ENG", "lead": "NOBODY"}, follow=True).content
    assert Team.objects.count() == 1
    assert AuditLog.objects.filter(action="directory.department_created").count() == 1 and AuditLog.objects.filter(action="directory.team_created").count() == 1


def test_team_members_added_by_admin_or_manager_active_people_only_and_once(people):
    admin, boss, emp, gone = people
    d = services.create_department("ENG", "Engineering", admin)
    t = services.create_team("CORE", "Core", d, None, admin)
    url = reverse("directory:add_team_member", args=[t.code])
    page = _c(boss).get(reverse("directory:team_detail", args=[t.code])).content.decode()
    assert "Add to team" in page
    assert "Add to team" not in _c(emp).get(reverse("directory:team_detail", args=[t.code])).content.decode()
    r = _c(emp).post(url, {"employee_id": "TU-EMP"}, follow=True)
    assert b"Only administrators and managers can add team members." in r.content and TeamMembership.objects.count() == 0
    # the refusal is the same whether or not the ID exists: no way to probe employee IDs
    r2 = _c(emp).post(url, {"employee_id": "NO-SUCH-ID"}, follow=True)
    assert b"Only administrators and managers can add team members." in r2.content and b"Enter the employee ID" not in r2.content
    r = _c(boss).post(url, {"employee_id": "tu-emp"}, follow=True)
    assert b"Worker Person added to Core." in r.content and TeamMembership.objects.filter(team=t, user=emp).count() == 1
    assert b"already a member" in _c(admin).post(url, {"employee_id": "TU-EMP"}, follow=True).content
    assert b"Only an active person can join a team." in _c(admin).post(url, {"employee_id": "TU-GONE"}, follow=True).content
    assert b"Enter the employee ID of a person." in _c(admin).post(url, {"employee_id": "NOBODY"}, follow=True).content
    assert TeamMembership.objects.count() == 1
    assert _c(admin).get(url).status_code == 405


def test_stale_admin_object_is_refused_for_department_team_and_member(people):
    admin, boss, emp, gone = people
    d = services.create_department("ENG", "Engineering", admin)
    stale = CustomUser.objects.get(pk=admin.pk)
    CustomUser.objects.filter(pk=admin.pk).update(role=CustomUser.Role.EMPLOYEE)
    from django.core.exceptions import PermissionDenied

    with pytest.raises(PermissionDenied):
        services.create_department("NEW", "New", stale)
    with pytest.raises(PermissionDenied):
        services.create_team("T1", "T1", d, None, stale)
    with pytest.raises(PermissionDenied):
        services.create_team("T1", "T1", d, None, None)  # no actor is no longer a way around the rule
    assert Department.objects.count() == 1 and Team.objects.count() == 0


def test_directory_list_shows_the_manage_link_to_admins_only(people):
    admin, boss, emp, gone = people
    assert "Departments and teams" in _c(admin).get(reverse("directory:list")).content.decode()
    assert "Departments and teams" not in _c(boss).get(reverse("directory:list")).content.decode()


def test_unique_constraints_back_up_the_lead_and_membership_checks(people):
    """The checks after a lock read plain rows; the database constraints are what stop a concurrent duplicate. Shown directly."""
    from django.db import IntegrityError, transaction

    admin, boss, emp, gone = people
    d = services.create_department("ENG", "Engineering", admin)
    t = services.create_team("CORE", "Core", d, boss, admin)
    with pytest.raises(IntegrityError), transaction.atomic():
        Team.objects.create(code="OTHER", name="Other", department=d, lead=boss)  # one lead, one team
    TeamMembership.objects.create(team=t, user=emp)
    with pytest.raises(IntegrityError), transaction.atomic():
        TeamMembership.objects.create(team=t, user=emp)
    assert Department._meta.get_field("code").max_length == 32 and Department._meta.get_field("name").max_length == 128
    assert Team._meta.get_field("code").max_length == 32 and Team._meta.get_field("name").max_length == 128


def test_onboarding_admin_and_manager_keep_what_the_role_check_allowed_suspended_or_inactive_do_not(people):
    """Compatibility: the old services checked only the role string. A person still onboarding with an admin or manager role keeps that
    access; a suspended or deactivated one, or one demoted since the object was loaded, is refused (the identity is re-read)."""
    from django.core.exceptions import PermissionDenied

    admin, boss, emp, gone = people
    onb_admin = _emp("TU-OA", "Onboarding Admin", CustomUser.Role.ADMIN, CustomUser.Status.ONBOARDING)
    onb_boss = _emp("TU-OB", "Onboarding Boss", CustomUser.Role.MANAGER, CustomUser.Status.ONBOARDING)
    d = services.create_department("ONB", "Onboarding Dept", onb_admin)
    t = services.create_team("OT", "Onboarding Team", d, None, onb_admin)
    services.add_team_member(t, emp, onb_boss)
    assert TeamMembership.objects.filter(team=t, user=emp).exists()
    for status in (CustomUser.Status.SUSPENDED,):
        CustomUser.objects.filter(pk=onb_admin.pk).update(status=status)
        with pytest.raises(PermissionDenied):
            services.create_department("ONB2", "x", onb_admin)
        CustomUser.objects.filter(pk=onb_boss.pk).update(status=status)
        with pytest.raises(PermissionDenied):
            services.add_team_member(t, gone, onb_boss)
    CustomUser.objects.filter(pk=onb_admin.pk).update(status=CustomUser.Status.ONBOARDING, is_active=False)
    with pytest.raises(PermissionDenied):
        services.create_team("OT2", "x", d, None, onb_admin)
