import datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.urls import reverse

from apps.core.models import AuditLog
from apps.tasks import projects as pj
from apps.tasks.models import Column, Milestone, ProjectTask
from tests.unit.test_tasks_projects import _c, _member, _u


@pytest.fixture
def team(db):
    lead, member, stranger = _u("SC-L"), _u("SC-M"), _u("SC-S")
    p = pj.create_project(lead, "P")
    _member(p, member)
    return lead, member, stranger, p


def _names(p):
    return list(Column.objects.filter(project=p).order_by("position", "id").values_list("name", flat=True))


def test_milestone_delete_clears_links_keeps_tasks_and_is_lead_only(team):
    lead, member, stranger, p = team
    ms = pj.create_milestone(lead, p, "Alpha", datetime.date(2026, 12, 1))
    col = p.columns.first().pk
    t = pj.add_task(lead, p, col, "T")
    pj.set_milestone(lead, t, ms.pk)
    v = ProjectTask.objects.get(pk=t.pk).version
    with pytest.raises(PermissionDenied):
        pj.delete_milestone(member, p, ms.pk)
    with pytest.raises(Http404):
        pj.delete_milestone(stranger, p, ms.pk)
    assert pj.delete_milestone(lead, p, ms.pk) == 1
    t.refresh_from_db()
    assert t.milestone_id is None and t.version == v + 1 and t.deleted_at is None
    assert Milestone.objects.get(pk=ms.pk).deleted_at is not None
    assert list(pj.milestones_of(p)) == []
    with pytest.raises(Http404):
        pj.delete_milestone(lead, p, ms.pk)
    with pytest.raises(ValidationError):
        pj.set_milestone(lead, t, ms.pk)
    other = pj.create_project(lead, "O")
    ms2 = pj.create_milestone(lead, other, "X")
    with pytest.raises(Http404):
        pj.delete_milestone(lead, p, ms2.pk)  # another project's milestone
    assert AuditLog.objects.filter(action="tasks.milestone.delete").count() == 1


def test_columns_add_rename_move_and_guards(team):
    lead, member, stranger, p = team
    assert _names(p) == ["To do", "Doing", "Done"]
    c = pj.add_column(lead, p, " Review ")
    assert _names(p)[-1] == "Review"
    with pytest.raises(ValidationError, match="already has"):
        pj.add_column(lead, p, "review")
    for bad in ("", "x" * 61):
        with pytest.raises(ValidationError, match="up to 60"):
            pj.add_column(lead, p, bad)
    pj.rename_column(lead, p, c.pk, "QA")
    with pytest.raises(ValidationError, match="Done"):
        pj.rename_column(lead, p, c.pk, "done")
    done = Column.objects.get(project=p, name="Done")
    with pytest.raises(ValidationError, match="Done"):
        pj.rename_column(lead, p, done.pk, "Finished")
    with pytest.raises(ValidationError, match="already has"):
        pj.rename_column(lead, p, c.pk, "Doing")
    pj.move_column(lead, p, c.pk, -1)
    assert _names(p) == ["To do", "Doing", "QA", "Done"]
    pj.move_column(lead, p, c.pk, 1)
    pj.move_column(lead, p, c.pk, 1)  # at the right edge: no change
    assert _names(p) == ["To do", "Doing", "Done", "QA"]
    with pytest.raises(ValidationError):
        pj.move_column(lead, p, c.pk, 2)
    with pytest.raises(PermissionDenied):
        pj.add_column(member, p, "Z")
    with pytest.raises(Http404):
        pj.add_column(stranger, p, "Z")
    other = pj.create_project(lead, "O")
    with pytest.raises(Http404):
        pj.rename_column(lead, other, c.pk, "Cross")
    for i in range(20):
        try:
            pj.add_column(lead, p, f"c{i}")
        except ValidationError as e:
            assert "up to 12" in str(e)
            break
    else:
        raise AssertionError("no column cap")


def test_column_delete_rules_and_trashed_tasks_move(team):
    lead, member, stranger, p = team
    todo, doing, done = list(Column.objects.filter(project=p).order_by("position"))
    t = pj.add_task(lead, p, doing.pk, "Live")
    with pytest.raises(ValidationError, match="Move this column's tasks"):
        pj.delete_column(lead, p, doing.pk)
    with pytest.raises(ValidationError, match="Done"):
        pj.delete_column(lead, p, done.pk)
    pj.delete_task(lead, t)
    assert pj.delete_column(lead, p, doing.pk) == 1
    assert _names(p) == ["To do", "Done"]
    t.refresh_from_db()
    assert t.column_id == todo.pk and t.deleted_at is not None
    pj.restore_task(lead, t)
    assert ProjectTask.objects.get(pk=t.pk).deleted_at is None
    ProjectTask.objects.filter(pk=t.pk).delete()
    pj.delete_column(lead, p, todo.pk)
    with pytest.raises(ValidationError):
        pj.delete_column(lead, p, Column.objects.get(project=p).pk)  # the last column is "Done"


def test_views(team):
    lead, member, stranger, p = team
    ms = pj.create_milestone(lead, p, "Alpha")
    page = reverse("tasks:project", args=[p.public_id])
    lp = _c(lead).get(page).content.decode()
    assert "Delete milestone Alpha" in lp and 'aria-label="New column name"' in lp and "Move column Doing left" in lp
    mp = _c(member).get(page).content.decode()
    assert "Delete milestone" not in mp and "New column name" not in mp
    r = _c(lead).post(reverse("tasks:column_add", args=[p.public_id]), {"name": "QA"}, follow=True)
    assert "Column added." in r.content.decode()
    qa = Column.objects.get(project=p, name="QA")
    r = _c(lead).post(reverse("tasks:column_rename", args=[p.public_id, qa.pk]), {"name": "Done"}, follow=True)
    assert 'keeps its name' in r.content.decode()
    r = _c(member).post(reverse("tasks:column_delete", args=[p.public_id, qa.pk]), follow=True)
    assert "Only a project lead" in r.content.decode() and Column.objects.filter(pk=qa.pk).exists()
    assert _c(stranger).post(reverse("tasks:column_delete", args=[p.public_id, qa.pk])).status_code == 404
    assert _c(lead).post(reverse("tasks:column_move", args=[p.public_id, qa.pk]), {"direction": "7"}).status_code == 404
    r = _c(lead).post(reverse("tasks:column_delete", args=[p.public_id, qa.pk]), follow=True)
    assert "Column deleted." in r.content.decode()
    r = _c(lead).post(reverse("tasks:milestone_delete", args=[p.public_id, ms.pk]), follow=True)
    assert "Milestone deleted." in r.content.decode() and "Delete milestone Alpha" not in r.content.decode()


def test_trashed_tasks_fall_back_to_a_non_done_column_with_a_version_bump_and_legacy_done_is_protected(team):
    lead, member, stranger, p = team
    todo, doing, done = list(Column.objects.filter(project=p).order_by("position"))
    pj.move_column(lead, p, todo.pk, 1)
    pj.move_column(lead, p, todo.pk, 1)  # order: Doing, Done, To do
    t = pj.add_task(lead, p, todo.pk, "T")
    pj.delete_task(lead, t)
    pj.move_column(lead, p, doing.pk, 1)  # Done, Doing, To do... first is Done
    v = ProjectTask.objects.get(pk=t.pk).version
    assert _names(p)[0] in ("Done", "Doing")
    pj.delete_column(lead, p, todo.pk)
    t.refresh_from_db()
    assert t.column.name != "Done" and t.version == v + 1
    Column.objects.filter(pk=done.pk).update(name="done")  # a legacy lower-case name is still protected
    with pytest.raises(ValidationError, match="Done"):
        pj.rename_column(lead, p, done.pk, "Finished")
    with pytest.raises(ValidationError, match="Done"):
        pj.delete_column(lead, p, done.pk)


def test_a_deleted_milestone_cannot_be_edited_or_picked(team):
    lead, member, stranger, p = team
    ms = pj.create_milestone(lead, p, "Alpha")
    t = pj.add_task(lead, p, p.columns.first().pk, "T")
    pj.delete_milestone(lead, p, ms.pk)
    with pytest.raises(Http404):
        pj.edit_milestone(lead, p, ms.pk, "New", None)
    with pytest.raises(ValidationError, match="Pick a milestone"):
        pj.set_milestone(lead, t, ms.pk)
    page = reverse("tasks:project", args=[p.public_id])
    assert 'value="%d"' % ms.pk not in _c(lead).get(page).content.decode()
