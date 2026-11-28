import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AuditLog
from apps.tasks import projects as pj
from apps.tasks.models import ProjectMember, ProjectTask
from tests.unit.test_tasks_projects import _c, _member, _u


@pytest.fixture
def team(db):
    lead, member, other, stranger = _u("MB-L"), _u("MB-M"), _u("MB-O"), _u("MB-S")
    p = pj.create_project(lead, "P")
    _member(p, member)
    return lead, member, other, stranger, p


def _live(p, u):
    return ProjectMember.objects.filter(project=p, person=u, removed_at__isnull=True).first()


def test_lead_adds_and_the_new_member_sees_the_project_and_can_be_assigned(team):
    lead, member, other, stranger, p = team
    with pytest.raises(Http404):
        pj.get_project(other, p.public_id)
    pj.add_member(lead, p, other)
    assert _live(p, other).role == "member"
    assert pj.get_project(other, p.public_id) == p
    t = pj.add_task(lead, p, p.columns.first().pk, "T")
    assert pj.assign_task(lead, t, other).assignee_id == other.pk
    assert AuditLog.objects.filter(action="tasks.member.add").count() == 1


def test_add_refusals(team):
    lead, member, other, stranger, p = team
    with pytest.raises(PermissionDenied):
        pj.add_member(member, p, other)
    with pytest.raises(Http404):
        pj.add_member(stranger, p, other)
    with pytest.raises(ValidationError, match="already a member"):
        pj.add_member(lead, p, member)
    with pytest.raises(ValidationError, match="role"):
        pj.add_member(lead, p, other, "owner")
    with pytest.raises(ValidationError, match="No active employee"):
        pj.add_member(lead, p, None)
    other.is_active = False
    other.save()
    with pytest.raises(ValidationError, match="No active employee"):
        pj.add_member(lead, p, other)
    assert _live(p, other) is None


def test_remove_unassigns_tasks_keeps_comments_and_a_removed_person_can_be_re_added(team):
    lead, member, other, stranger, p = team
    col = p.columns.first().pk
    t1, t2 = pj.add_task(lead, p, col, "A"), pj.add_task(lead, p, col, "B")
    pj.assign_task(lead, t1, member)
    c = pj.add_comment(member, t1, "hello")
    v = ProjectTask.objects.get(pk=t1.pk).version
    assert pj.remove_member(lead, p, member) == 1
    t1.refresh_from_db()
    assert t1.assignee_id is None and t1.version == v + 1 and t2.assignee_id is None
    assert c.pk and c.author_id == member.pk
    with pytest.raises(Http404):
        pj.get_project(member, p.public_id)
    with pytest.raises(ValidationError, match="not a member"):
        pj.remove_member(lead, p, member)
    pj.add_member(lead, p, member, "lead")
    assert _live(p, member).role == "lead"
    assert ProjectMember.objects.filter(project=p, person=member).count() == 1


def test_member_may_leave_but_not_remove_others_and_the_last_lead_stays(team):
    lead, member, other, stranger, p = team
    pj.add_member(lead, p, other)
    with pytest.raises(PermissionDenied):
        pj.remove_member(member, p, other)
    pj.remove_member(member, p, member)
    assert _live(p, member) is None
    with pytest.raises(ValidationError, match="at least one lead"):
        pj.remove_member(lead, p, lead)
    with pytest.raises(ValidationError, match="at least one lead"):
        pj.set_member_role(lead, p, lead, "member")
    pj.set_member_role(lead, p, other, "lead")
    pj.set_member_role(lead, p, lead, "member")
    assert _live(p, lead).role == "member"
    with pytest.raises(PermissionDenied):
        pj.set_member_role(lead, p, other, "member")  # the first lead is now a member
    pj.set_member_role(other, p, lead, "lead")
    pj.remove_member(other, p, other)  # a lead may leave while another lead remains
    assert _live(p, other) is None


def test_views_forms_for_lead_and_messages(team):
    lead, member, other, stranger, p = team
    page = reverse("tasks:project", args=[p.public_id])
    lp = _c(lead).get(page).content.decode()
    assert 'aria-label="Employee ID to add"' in lp and "Remove P MB-M" in lp and "(MB-M)" in lp
    mp = _c(member).get(page).content.decode()
    assert "Employee ID to add" not in mp and "Leave this project" in mp and "Remove P MB-L" not in mp and "(MB-" not in mp
    r = _c(lead).post(reverse("tasks:member_add", args=[p.public_id]), {"employee_id": " mb-o ", "role": "member"}, follow=True)
    assert "Member added." in r.content.decode() and _live(p, other)
    r = _c(lead).post(reverse("tasks:member_add", args=[p.public_id]), {"employee_id": "NOPE"}, follow=True)
    assert "No active employee" in r.content.decode()
    assert _c(stranger).post(reverse("tasks:member_add", args=[p.public_id]), {"employee_id": "MB-S"}).status_code == 404
    r = _c(member).post(reverse("tasks:member_add", args=[p.public_id]), {"employee_id": "MB-S"}, follow=True)
    assert "Only a project lead" in r.content.decode() and _live(p, stranger) is None
    r = _c(member).post(reverse("tasks:member_remove", args=[p.public_id]), {"person": member.pk}, follow=True)
    assert "You left the project." in r.content.decode() and _live(p, member) is None
    assert _c(member).get(page).status_code == 404
    r = _c(lead).post(reverse("tasks:member_remove", args=[p.public_id]), {"person": lead.pk}, follow=True)
    assert "at least one lead" in r.content.decode() and _live(p, lead)
    r = _c(lead).post(reverse("tasks:member_role", args=[p.public_id]), {"person": other.pk, "role": "lead"}, follow=True)
    assert "Role saved." in r.content.decode() and _live(p, other).role == "lead"
    assert _c(lead).post(reverse("tasks:member_remove", args=[p.public_id]), {"person": "abc"}).status_code == 404


# ---- concurrency (TiDB only): the member changes read membership with locking reads under the project lock ----


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("locked", [True, False])
@pytest.mark.parametrize("kind", ["demote", "remove"])
def test_race_two_leads_change_each_other_never_leaves_no_lead(monkeypatch, locked, kind):
    from tests.unit.test_tasks_projects import _need_mysql, _setup_race
    from tests.unit.test_drive_services import _threads

    _need_mysql()
    _setup_race(monkeypatch, locked, 2)
    if not locked:
        monkeypatch.setattr(pj, "_for_update", lambda qs: qs)
    bad = 0
    for i in range(2 if locked else 3):
        a, b = _u(f"RC-A{kind[:1]}{i}{locked}"), _u(f"RC-B{kind[:1]}{i}{locked}")
        p = pj.create_project(a, "P")
        pj.add_member(a, p, b, "lead")
        if kind == "demote":
            fns = [lambda: pj.set_member_role(a, p, b, "member"), lambda: pj.set_member_role(b, p, a, "member")]
        else:
            fns = [lambda: pj.remove_member(a, p, b), lambda: pj.remove_member(b, p, a)]
        out = _threads(fns)
        assert all(o == "ok" or o.startswith(("refused", "error:Http404")) for o in out), out
        if not ProjectMember.objects.filter(project=p, role="lead", removed_at__isnull=True).exists():
            bad += 1
    if locked:
        assert bad == 0
    else:
        assert bad == 3, bad  # control: without the project lock and locking reads every round loses its last lead


@pytest.mark.django_db(transaction=True)
def test_race_two_leads_add_the_same_person_once(monkeypatch):
    from tests.unit.test_tasks_projects import _need_mysql, _setup_race
    from tests.unit.test_drive_services import _threads

    _need_mysql()
    _setup_race(monkeypatch, True, 2)
    for i in range(2):
        a, b, c = _u(f"RA-A{i}"), _u(f"RA-B{i}"), _u(f"RA-C{i}")
        p = pj.create_project(a, "P")
        pj.add_member(a, p, b, "lead")
        out = _threads([lambda: pj.add_member(a, p, c), lambda: pj.add_member(b, p, c, "lead")])
        assert sorted(out)[0] == "ok" and out.count("ok") == 1 and all(o == "ok" or o.startswith("refused") for o in out), out
        assert ProjectMember.objects.filter(project=p, person=c).count() == 1
