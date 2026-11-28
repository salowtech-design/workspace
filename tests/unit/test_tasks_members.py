import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from apps.core.models import AuditLog
from apps.tasks import projects as pj
from apps.tasks.models import Project, ProjectMember, ProjectTask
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


def _forced_interleave(monkeypatch, kind, project_lock, locking_reads):
    """Two leads change each other. Lead A judges, then stops just before its write until B has finished and committed (or 2 s pass when
    the project lock keeps B out). B starts only after A has judged. So the order is forced, not left to timing."""
    import threading

    from tests.unit.test_drive_services import _threads

    a, b = _u("RD-A"), _u("RD-B")
    p = pj.create_project(a, "P")
    pj.add_member(a, p, b, "lead")
    a_ready, b_done, me = threading.Event(), threading.Event(), threading.local()
    if not project_lock:
        monkeypatch.setattr(pj, "_lock_project", lambda x: Project.objects.get(pk=x.pk))
    if not locking_reads:
        monkeypatch.setattr(pj, "_for_update", lambda qs: qs)

    def pause():
        if me.name == "A":
            a_ready.set()
            b_done.wait(timeout=2.0)

    monkeypatch.setattr(pj, "_pause", pause)
    act = (lambda u, v: pj.set_member_role(u, p, v, "member")) if kind == "demote" else (lambda u, v: pj.remove_member(u, p, v))

    def run_a():
        me.name = "A"
        act(a, b)

    def run_b():
        me.name = "B"
        assert a_ready.wait(timeout=10)
        try:
            act(b, a)
        finally:
            b_done.set()

    out = _threads([run_a, run_b])
    leads = ProjectMember.objects.filter(project=p, role="lead", removed_at__isnull=True).count()
    return out, leads


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["demote", "remove"])
def test_forced_race_two_leads_with_the_fix_keeps_one_lead(monkeypatch, kind):
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    out, leads = _forced_interleave(monkeypatch, kind, project_lock=True, locking_reads=True)
    assert leads == 1, (out, leads)
    assert out.count("ok") == 1 and all(o == "ok" or o.startswith(("refused", "error:Http404")) for o in out), out


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["demote", "remove"])
def test_forced_race_control_without_project_lock_loses_every_lead(monkeypatch, kind):
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    out, leads = _forced_interleave(monkeypatch, kind, project_lock=False, locking_reads=False)
    assert leads == 0 and out == ["ok", "ok"], (out, leads)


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


# ---- column delete versus the other writers that put a task into a column ----


def _column_race(monkeypatch, kind, project_lock, locking_reads):
    """A puts a task into column X (add, move or restore) and stops just before its write. B then deletes X, which holds no live task
    yet. With the project lock B waits for A, then sees the live task and refuses. Without it B deletes X under A."""
    import threading

    from tests.unit.test_drive_services import _threads

    a = _u("CR-A")
    p = pj.create_project(a, "P")
    cols = list(p.columns.order_by("position", "id"))
    x = cols[1]
    seed = pj.add_task(a, p, cols[0].pk, "seed")
    if kind == "restore":
        t = pj.add_task(a, p, x.pk, "gone")
        pj.delete_task(a, t)
    a_ready, b_done, me = threading.Event(), threading.Event(), threading.local()
    if not project_lock:
        monkeypatch.setattr(pj, "_lock_project", lambda q: Project.objects.get(pk=q.pk))
    if not locking_reads:
        monkeypatch.setattr(pj, "_for_update", lambda qs: qs)

    def pause():
        if me.name == "A":
            a_ready.set()
            b_done.wait(timeout=2.0)

    monkeypatch.setattr(pj, "_pause", pause)

    def run_a():
        me.name = "A"
        if kind == "add":
            pj.add_task(a, p, x.pk, "new")
        elif kind == "move":
            pj.move_task(a, seed, x.pk, seed.version)
        else:
            pj.restore_task(a, t)

    def run_b():
        me.name = "B"
        assert a_ready.wait(timeout=10)
        try:
            pj.delete_column(a, p, x.pk)
        finally:
            b_done.set()

    out = _threads([run_a, run_b])
    from apps.tasks.models import Column, ProjectTask

    orphans = ProjectTask.objects.filter(project=p, deleted_at__isnull=True).exclude(
        column__in=Column.objects.filter(project=p)
    ).count()
    return out, orphans, Column.objects.filter(pk=x.pk).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["add", "move", "restore"])
def test_forced_race_column_delete_waits_for_a_task_writer(monkeypatch, kind):
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    out, orphans, col_left = _column_race(monkeypatch, kind, project_lock=True, locking_reads=True)
    assert out[0] == "ok" and out[1].startswith("refused") and col_left and orphans == 0, (out, orphans, col_left)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["add", "move", "restore"])
def test_forced_race_column_delete_control_without_lock_goes_wrong(monkeypatch, kind):
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    out, orphans, col_left = _column_race(monkeypatch, kind, project_lock=False, locking_reads=False)
    # observed: add and move hit the database foreign key (an unhandled error, a 500 in the app); restore returns ok/ok with the
    # column already gone. Either way it is not the locked outcome (ok, then refused).
    assert not (out[0] == "ok" and out[1].startswith("refused")) and (out == ["ok", "ok"] or any(o.startswith("error:IntegrityError") for o in out)), out


def _delete_first(monkeypatch, kind, locking_reads=True):
    """B deletes column X first and holds the project lock; A has already started (its transaction snapshot predates B's commit) and
    waits on the lock. A must then see X gone and answer the normal "Pick a column" refusal, not a database foreign key error.
    Observed on TiDB 8.5.1: this order gave the normal refusal even with plain reads, so there is no failing control here; the locking
    reads are a guard for engines whose plain read after a lock wait uses the older snapshot."""
    import threading
    import time

    from tests.unit.test_drive_services import _threads

    a = _u("DF-A")
    p = pj.create_project(a, "P")
    cols = list(p.columns.order_by("position", "id"))
    x = cols[1]
    seed = pj.add_task(a, p, cols[0].pk, "seed")
    if kind == "restore":
        t = pj.add_task(a, p, x.pk, "gone")
        pj.delete_task(a, t)
    a_started, me = threading.Event(), threading.local()
    real_lock = pj._lock_project

    def lock(q):
        if me.name == "A":
            a_started.set()
        return real_lock(q)

    def pause():
        if me.name == "B":
            assert a_started.wait(timeout=10)
            time.sleep(1.0)  # A is now blocked on the project lock with its snapshot taken

    monkeypatch.setattr(pj, "_lock_project", lock)
    monkeypatch.setattr(pj, "_pause", pause)
    if not locking_reads:
        monkeypatch.setattr(pj, "_for_update", lambda qs: qs)
    started_b = threading.Event()

    def run_b():
        me.name = "B"
        started_b.set()
        pj.delete_column(a, p, x.pk)

    def run_a():
        me.name = "A"
        assert started_b.wait(timeout=10)
        time.sleep(0.3)  # B takes the lock first
        if kind == "add":
            pj.add_task(a, p, x.pk, "new")
        elif kind == "move":
            pj.move_task(a, seed, x.pk, seed.version)
        else:
            pj.restore_task(a, t)

    out = _threads([run_b, run_a])
    return out, p, (t if kind == "restore" else None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["add", "move"])
def test_delete_column_first_then_writer_gets_the_normal_refusal(monkeypatch, kind):
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    out, p, _ = _delete_first(monkeypatch, kind)
    assert out[0] == "ok" and out[1].startswith("refused"), out


@pytest.mark.django_db(transaction=True)
def test_delete_column_first_then_restore_lands_in_the_column_the_task_was_moved_to(monkeypatch):
    from apps.tasks.models import Column
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    out, p, t = _delete_first(monkeypatch, "restore")
    assert out == ["ok", "ok"], out
    t.refresh_from_db()
    assert t.deleted_at is None and Column.objects.filter(pk=t.column_id, project=p).exists()
