"""Projects: create, see, members (add, remove, role), the board, tasks, milestones, comments.
Only a lead changes membership; anyone may leave on their own. Nothing here notifies anyone."""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Max
from django.db.models.functions import Lower
from django.http import Http404
from django.utils import timezone

from apps.core.foundation.audit import audit
from apps.tasks.models import Column, Milestone, Project, ProjectMember, ProjectTask
from apps.tasks.services import StaleVersion, _clean_notes, _clean_title, _due

DEFAULT_COLUMNS = ("To do", "Doing", "Done")  # build default, not policy


def _membership(user, project):
    return ProjectMember.objects.filter(
        project=project, person=user, removed_at__isnull=True, person__is_active=True
    ).first()


def can_view(user, project):
    return project.deleted_at is None and _membership(user, project) is not None


@transaction.atomic
def create_project(user, name):
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise ValidationError("A project needs a name of up to 120 characters.")
    p = Project.objects.create(name=name, created_by=user)
    ProjectMember.objects.create(project=p, person=user, role=ProjectMember.LEAD, added_by=user)
    Column.objects.bulk_create(
        [Column(project=p, name=n, position=i) for i, n in enumerate(DEFAULT_COLUMNS)]
    )
    audit(user, "tasks.project.create", "project", p.pk)
    return p


@transaction.atomic
def rename_project(user, project, name):
    """A lead renames the project. Same name rule as creating one, no uniqueness rule (there is none for creating). Judged on fresh data under
    the project lock, like every lead change. Every member sees the new name; nobody is notified (communication stays a user choice)."""
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise ValidationError("A project needs a name of up to 120 characters.")
    p = _lock_as_lead(user, project)
    if p.name != name:
        Project.objects.filter(pk=p.pk).update(name=name)
        audit(user, "tasks.project.rename", "project", p.pk)
    p.refresh_from_db()
    return p


def projects_for(user):
    return Project.objects.filter(
        deleted_at__isnull=True,
        members__person=user,
        members__removed_at__isnull=True,
    ).order_by("name", "id")


def get_project(user, public_id):
    """Anyone who is not a current member gets the same not-found as a missing project."""
    p = Project.objects.filter(public_id=public_id).first()
    if p is None or not can_view(user, p):
        raise Http404
    return p


def members_of(project):
    return (
        ProjectMember.objects.filter(project=project, removed_at__isnull=True)
        .select_related("person")
        .order_by("-role", "person__full_name", "id")
    )


def _lock_project(project):
    return Project.objects.select_for_update().get(pk=project.pk)


def _lock_as_lead(user, project):
    """Project row first, then judge membership on fresh data under that lock. Only a lead
    changes project tasks in this step (build default; wider roles are an open choice)."""
    p = _lock_project(project)
    m = _membership(user, p) if p.deleted_at is None else None
    if m is None:
        raise Http404
    if m.role != ProjectMember.LEAD:
        raise PermissionDenied
    return p


MEMBER_ROLES = (ProjectMember.LEAD, ProjectMember.MEMBER)


def _for_update(qs):
    """A locking read: it sees the latest committed rows, not the snapshot this transaction started with, and holds them until commit.
    Every membership fact a member change depends on is read this way, under the project lock."""
    return qs.select_for_update()


def _row(project, person):
    return _for_update(ProjectMember.objects.filter(project=project, person=person)).first()


def _live_lead_rows(project):
    from apps.accounts.models import CustomUser

    return list(
        _for_update(
            ProjectMember.objects.filter(
                project=project,
                role=ProjectMember.LEAD,
                removed_at__isnull=True,
                person_id__in=CustomUser.objects.filter(is_active=True).values("pk"),
            )
        )
    )


def _other_live_lead(project, row):
    return any(r.pk != row.pk for r in _live_lead_rows(project))


@transaction.atomic
def add_member(user, project, person, role=ProjectMember.MEMBER):
    """A lead adds an active person. Someone removed earlier is brought back with the new role. A current member is refused, not
    changed (use set_member_role). The new member sees the project and its tasks, and can then be assigned tasks."""
    p = _lock_as_lead(user, project)
    if role not in MEMBER_ROLES:
        raise ValidationError("Pick a role: lead or member.")
    if person is None or not person.is_active or getattr(person, "status", "active") != "active":
        raise ValidationError("No active employee with that ID.")
    row = _row(p, person)
    if row is not None and row.removed_at is None:
        raise ValidationError("That person is already a member of this project.")
    _pause()
    if row is None:
        try:
            with transaction.atomic():
                ProjectMember.objects.create(project=p, person=person, role=role, added_by=user)
        except IntegrityError:
            raise ValidationError("That person is already a member of this project.") from None
    else:
        ProjectMember.objects.filter(pk=row.pk).update(
            removed_at=None, role=role, added_by=user, added_at=timezone.now()
        )
    audit(user, "tasks.member.add", "project", p.pk, person=person.pk, role=role)


@transaction.atomic
def remove_member(user, project, person):
    """A lead removes a member, or a member leaves (person is the user). The last lead cannot go. Tasks the person held in this project become
    unassigned and their version bumped (no per-task assignment history is kept beyond the audit row); their comments stay. Returns how many tasks were unassigned."""
    p = _lock_project(project)
    me = _row(p, user) if p.deleted_at is None else None
    if me is None or me.removed_at is not None or not user.is_active:
        raise Http404
    if person.pk != user.pk and me.role != ProjectMember.LEAD:
        raise PermissionDenied
    row = _row(p, person)
    if row is None or row.removed_at is not None:
        raise ValidationError("That person is not a member of this project.")
    if row.role == ProjectMember.LEAD and not _other_live_lead(p, row):
        raise ValidationError("A project needs at least one lead. Make someone else a lead first.")
    _pause()
    ProjectMember.objects.filter(pk=row.pk).update(removed_at=timezone.now())
    n = ProjectTask.objects.filter(project=p, assignee=person, deleted_at__isnull=True).update(
        assignee=None, version=F("version") + 1, updated_at=timezone.now()
    )
    audit(user, "tasks.member.remove", "project", p.pk, person=person.pk, unassigned=n)
    return n


@transaction.atomic
def set_member_role(user, project, person, role):
    """A lead changes a current member's role. Demoting the last lead is refused."""
    p = _lock_as_lead(user, project)
    if role not in MEMBER_ROLES:
        raise ValidationError("Pick a role: lead or member.")
    row = _row(p, person)
    if row is None or row.removed_at is not None:
        raise ValidationError("That person is not a member of this project.")
    if row.role == role:
        return row
    if row.role == ProjectMember.LEAD and not _other_live_lead(p, row):
        raise ValidationError("A project needs at least one lead. Make someone else a lead first.")
    _pause()
    ProjectMember.objects.filter(pk=row.pk).update(role=role)
    audit(user, "tasks.member.role", "project", p.pk, person=person.pk, role=role)
    row.refresh_from_db()
    return row


def _pause():
    """Test hook, no-op."""


@transaction.atomic
def add_task(user, project, column_id, title, notes="", due=None):
    p = _lock_as_lead(user, project)
    col = _for_update(Column.objects.filter(pk=column_id, project=p)).first()  # current read: a column deleted a moment ago is gone
    if col is None:
        raise ValidationError("Pick a column of this project.")
    title, notes = _clean_title(title), _clean_notes(notes)
    _pause()
    top = ProjectTask.objects.filter(column=col, deleted_at__isnull=True).aggregate(
        m=Max("position")
    )["m"]
    t = ProjectTask.objects.create(
        project=p,
        column=col,
        title=title,
        notes=notes,
        due_date=due,
        position=0 if top is None else top + 1,
        created_by=user,
    )
    audit(user, "tasks.project_task.create", "project_task", t.pk, project=p.pk)
    return t


def _fresh_task(p, task):
    t = _for_update(ProjectTask.objects.filter(pk=task.pk, project=p, deleted_at__isnull=True)).first()
    if t is None:
        raise Http404
    return t


def deleted_tasks(user, project):
    """The project's deleted tasks, newest first. Same role as delete: a lead only."""
    p = get_project(user, project.public_id)
    m = _membership(user, p)
    if m is None or m.role != ProjectMember.LEAD:
        raise PermissionDenied
    return list(
        ProjectTask.objects.filter(project=p, deleted_at__isnull=False)
        .select_related("column", "assignee")
        .order_by("-deleted_at", "-id")
    )


@transaction.atomic
def restore_task(user, task):
    """Undo one delete. Same lead right as delete, judged on fresh rows under the project lock. The task comes back at the end of its own column
    with its notes, due date, assignee and milestone as they were; the version rises so a form opened before the delete is stale. A live task
    is refused, and a deleted project refuses everything (_lock_as_lead)."""
    p = _lock_as_lead(user, task.project)
    t = _for_update(ProjectTask.objects.filter(pk=task.pk, project=p)).first()  # current read: column_id may have moved in a column delete
    if t is None:
        raise Http404
    if t.deleted_at is None:
        raise ValidationError("That task is not in the trash.")
    top = ProjectTask.objects.filter(column_id=t.column_id, deleted_at__isnull=True).aggregate(m=Max("position"))["m"]
    _pause()
    ProjectTask.objects.filter(pk=t.pk, deleted_at__isnull=False).update(
        deleted_at=None, position=0 if top is None else top + 1, version=F("version") + 1, updated_at=timezone.now()
    )
    audit(user, "tasks.project_task.restore", "project_task", t.pk, project=p.pk)


@transaction.atomic
def move_task(user, task, column_id, expected_version):
    p = _lock_as_lead(user, task.project)
    t = _fresh_task(p, task)
    col = _for_update(Column.objects.filter(pk=column_id, project=p)).first()  # current read, see add_task
    if col is None:
        raise ValidationError("Pick a column of this project.")
    if t.column_id == col.pk:
        return t  # no-op: no version bump, no audit
    _pause()
    top = ProjectTask.objects.filter(column=col, deleted_at__isnull=True).aggregate(
        m=Max("position")
    )["m"]
    done = ProjectTask.objects.filter(pk=t.pk, version=expected_version).update(
        column=col,
        position=0 if top is None else top + 1,
        version=F("version") + 1,
        updated_at=timezone.now(),
    )
    if not done:
        raise StaleVersion("This task changed while you were looking at it.")
    audit(user, "tasks.project_task.move", "project_task", t.pk, to_column=col.pk)
    t.refresh_from_db()
    return t


@transaction.atomic
def assign_task(user, task, person, expected_version=None):
    """Only a current member of this project can be assigned, so assigning never shows the
    project to a new person. No notice is sent."""
    p = _lock_as_lead(user, task.project)
    t = _fresh_task(p, task)
    if person is not None and not (person.is_active and _membership(person, p) is not None):
        raise ValidationError("That person is not a member of this project.")
    if t.assignee_id == getattr(person, "pk", None):
        return t  # nothing changes: no version bump, no audit (a stale version is not checked)
    _pause()
    q = ProjectTask.objects.filter(pk=t.pk)
    if expected_version is not None:
        q = q.filter(version=expected_version)
    if not q.update(assignee=person, version=F("version") + 1, updated_at=timezone.now()):
        raise StaleVersion("This task changed while you were looking at it.")
    audit(
        user,
        "tasks.project_task.assign",
        "project_task",
        t.pk,
        assignee=getattr(person, "pk", None),
    )
    t.refresh_from_db()
    return t


def assigned_in_projects(user):
    """Project tasks given to this person, only in projects where they are still a member. Read
    only: no notice and no change; the task is worked on in its project."""
    return (
        ProjectTask.objects.filter(
            assignee=user,
            deleted_at__isnull=True,
            project__deleted_at__isnull=True,
            project__members__person=user,
            project__members__removed_at__isnull=True,
        )
        .select_related("project", "column")
        .distinct()
        .order_by("due_date", "id")
    )


def tasks_by_column(project, q="", milestone=None, overdue_before=None):
    """Board rows by column. Filters narrow what is shown and never change data:
    q = title contains (case-insensitive), milestone = a Milestone pk of this project or
    "none" (tasks with no milestone), overdue_before = a date: due before it and not in Done."""
    rows = ProjectTask.objects.filter(project=project, deleted_at__isnull=True)
    if q:
        # Lower() on both sides: icontains relied on the column collation, which is
        # case-sensitive on the real TiDB test store (found by the real-stack run).
        rows = rows.annotate(_lt=Lower("title")).filter(_lt__contains=q.lower())
    if milestone == "none":
        rows = rows.filter(milestone__isnull=True)
    elif milestone is not None:
        rows = rows.filter(milestone_id=milestone, milestone__project=project)
    if overdue_before is not None:
        rows = rows.filter(due_date__lt=overdue_before).exclude(column__name="Done")
    rows = rows.select_related("milestone", "assignee").order_by("position", "id")
    out = {}
    for t in rows:
        out.setdefault(t.column_id, []).append(t)
    return out


def get_task(user, public_id):
    t = (
        ProjectTask.objects.filter(public_id=public_id, deleted_at__isnull=True)
        .select_related("project")
        .first()
    )
    if t is None or not can_view(user, t.project):
        raise Http404
    return t


_EDITABLE = {"title", "notes", "due_date"}


@transaction.atomic
def edit_task(user, task, expected_version, **changes):
    unknown = set(changes) - _EDITABLE
    if unknown:
        raise ValidationError("That field cannot be edited.")
    p = _lock_as_lead(user, task.project)
    t = _fresh_task(p, task)
    if not changes:
        return t  # nothing sent: no version bump, no audit
    fields = {}
    if "title" in changes:
        fields["title"] = _clean_title(changes["title"])
    if "notes" in changes:
        fields["notes"] = _clean_notes(changes["notes"])
    if "due_date" in changes:
        fields["due_date"] = _due(changes["due_date"])
    _pause()
    done = ProjectTask.objects.filter(pk=t.pk, version=expected_version).update(
        version=F("version") + 1, updated_at=timezone.now(), **fields
    )
    if not done:
        raise StaleVersion("This task changed while you were editing.")
    audit(user, "tasks.project_task.update", "project_task", t.pk, fields=sorted(fields))
    t.refresh_from_db()
    return t


@transaction.atomic
def delete_task(user, task):
    """Soft delete under the project lock. Nothing is erased; a lead restores it from the project's Trash."""
    p = _lock_as_lead(user, task.project)
    t = _fresh_task(p, task)
    _pause()
    ProjectTask.objects.filter(pk=t.pk, deleted_at__isnull=True).update(
        deleted_at=timezone.now(), updated_at=timezone.now()
    )
    audit(user, "tasks.project_task.delete", "project_task", t.pk, project=p.pk)


@transaction.atomic
def create_milestone(user, project, name, due=None):
    p = _lock_as_lead(user, project)
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise ValidationError("A milestone needs a name of up to 120 characters.")
    if due is not None and not isinstance(due, datetime.date):
        raise ValidationError("Use a date like 2026-12-31.")
    m = Milestone.objects.create(project=p, name=name, due_date=due, created_by=user)
    audit(user, "tasks.milestone.create", "milestone", m.pk, project=p.pk)
    return m


@transaction.atomic
def edit_milestone(user, project, milestone_id, name, due=None):
    """A lead changes a milestone's name and due date (an empty date clears it). Same rules as creating one. The milestone must be a live one of
    this project, judged under the project lock. There is no version on a milestone, so two leads saving at once means the last save wins."""
    p = _lock_as_lead(user, project)
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise ValidationError("A milestone needs a name of up to 120 characters.")
    if due is not None and not isinstance(due, datetime.date):
        raise ValidationError("Use a date like 2026-12-31.")
    ms = _for_update(Milestone.objects.filter(pk=milestone_id, project=p, deleted_at__isnull=True)).first()
    if ms is None:
        raise Http404
    if (ms.name, ms.due_date) != (name, due):
        Milestone.objects.filter(pk=ms.pk).update(name=name, due_date=due)
        audit(user, "tasks.milestone.edit", "milestone", ms.pk, project=p.pk)
    ms.refresh_from_db()
    return ms


@transaction.atomic
def delete_milestone(user, project, milestone_id):
    """A lead deletes a milestone (soft: the row stays). Tasks keep everything else; their milestone link is cleared and their version bumped.
    Returns how many tasks were unlinked."""
    p = _lock_as_lead(user, project)
    ms = _for_update(Milestone.objects.filter(pk=milestone_id, project=p, deleted_at__isnull=True)).first()
    if ms is None:
        raise Http404
    now = timezone.now()
    n = ProjectTask.objects.filter(project=p, milestone=ms).update(
        milestone=None, version=F("version") + 1, updated_at=now
    )
    Milestone.objects.filter(pk=ms.pk).update(deleted_at=now)
    audit(user, "tasks.milestone.delete", "milestone", ms.pk, project=p.pk, unlinked=n)
    return n


COLUMN_MAX = 12  # build default, not policy
PROTECTED_COLUMN = "Done"  # progress and overdue views are defined by this name, so it cannot be renamed, removed or reused


def _column_name(name):
    name = (name or "").strip()
    if not name or len(name) > 60:
        raise ValidationError("A column needs a name of up to 60 characters.")
    return name


def _name_taken(p, name, exclude_pk=None):
    low = name.lower()
    return any(
        c.name.lower() == low for c in _for_update(Column.objects.filter(project=p)) if c.pk != exclude_pk
    )


def _is_done(name):
    return name.lower() == PROTECTED_COLUMN.lower()


def _renumber(p, ordered):
    for i, c in enumerate(ordered):
        if c.position != i:
            Column.objects.filter(pk=c.pk).update(position=i)


@transaction.atomic
def add_column(user, project, name):
    p = _lock_as_lead(user, project)
    name = _column_name(name)
    cols = list(_for_update(Column.objects.filter(project=p)).order_by("position", "id"))
    if len(cols) >= COLUMN_MAX:
        raise ValidationError(f"A project can have up to {COLUMN_MAX} columns.")
    if _name_taken(p, name):
        raise ValidationError("This project already has a column with that name.")
    c = Column.objects.create(project=p, name=name, position=len(cols))
    audit(user, "tasks.column.add", "column", c.pk, project=p.pk)
    return c


@transaction.atomic
def rename_column(user, project, column_id, name):
    p = _lock_as_lead(user, project)
    c = _for_update(Column.objects.filter(pk=column_id, project=p)).first()
    if c is None:
        raise Http404
    name = _column_name(name)
    if c.name == name:
        return c
    if _is_done(c.name) or _is_done(name):
        raise ValidationError('The "Done" column keeps its name: progress and overdue use it.')
    if _name_taken(p, name, c.pk):
        raise ValidationError("This project already has a column with that name.")
    Column.objects.filter(pk=c.pk).update(name=name)
    audit(user, "tasks.column.rename", "column", c.pk, project=p.pk)
    c.refresh_from_db()
    return c


@transaction.atomic
def move_column(user, project, column_id, direction):
    """Swap a column with its neighbour; direction is -1 (left) or 1 (right). At the edge nothing changes."""
    p = _lock_as_lead(user, project)
    if direction not in (-1, 1):
        raise ValidationError("Move a column left or right.")
    cols = list(_for_update(Column.objects.filter(project=p)).order_by("position", "id"))
    idx = next((i for i, c in enumerate(cols) if c.pk == column_id), None)
    if idx is None:
        raise Http404
    j = idx + direction
    if 0 <= j < len(cols):
        cols[idx], cols[j] = cols[j], cols[idx]
        _renumber(p, cols)
        audit(user, "tasks.column.move", "column", column_id, project=p.pk, direction=direction)
    return cols


@transaction.atomic
def delete_column(user, project, column_id):
    """Refused while the column holds live tasks, for "Done", and for the last column. Deleted (trashed) tasks in it move to the
    first remaining column that is not Done (version bumped) so a lead can still restore them. Returns how many trashed tasks moved."""
    p = _lock_as_lead(user, project)
    cols = list(_for_update(Column.objects.filter(project=p)).order_by("position", "id"))
    c = next((x for x in cols if x.pk == column_id), None)
    if c is None:
        raise Http404
    if _is_done(c.name):
        raise ValidationError('The "Done" column cannot be removed: progress and overdue use it.')
    if len(cols) <= 1:
        raise ValidationError("A project needs at least one column.")
    if list(_for_update(ProjectTask.objects.filter(column=c, deleted_at__isnull=True).values_list("pk", flat=True)[:1])):
        raise ValidationError("Move this column's tasks to another column first.")
    rest = [x for x in cols if x.pk != c.pk]
    target = next((x for x in rest if not _is_done(x.name)), rest[0])  # not Done, so a restored task does not count as finished
    _pause()
    n = ProjectTask.objects.filter(column=c).update(column=target, version=F("version") + 1)
    Column.objects.filter(pk=c.pk).delete()
    _renumber(p, [x for x in cols if x.pk != c.pk])
    audit(user, "tasks.column.delete", "column", column_id, project=p.pk, trashed_moved=n)
    return n


@transaction.atomic
def set_milestone(user, task, milestone_id, expected_version=None):
    """Point a task at a milestone of its own project, or clear it (empty id)."""
    p = _lock_as_lead(user, task.project)
    t = _fresh_task(p, task)
    ms = None
    if milestone_id not in (None, ""):
        ms = _for_update(Milestone.objects.filter(pk=milestone_id, project=p, deleted_at__isnull=True)).first()
        if ms is None:
            raise ValidationError("Pick a milestone of this project.")
    if t.milestone_id == getattr(ms, "pk", None):
        return t  # no-op: no version bump, no audit
    _pause()
    q = ProjectTask.objects.filter(pk=t.pk)
    if expected_version is not None:
        q = q.filter(version=expected_version)
    if not q.update(milestone=ms, version=F("version") + 1, updated_at=timezone.now()):
        raise StaleVersion("This task changed while you were looking at it.")
    audit(
        user,
        "tasks.project_task.milestone",
        "project_task",
        t.pk,
        milestone=getattr(ms, "pk", None),
    )
    t.refresh_from_db()
    return t


def milestones_of(project):
    from django.db.models import Count, Q

    return (
        Milestone.objects.filter(project=project, deleted_at__isnull=True)
        .annotate(
            total=Count("tasks", filter=Q(tasks__deleted_at__isnull=True)),
            in_done=Count(
                "tasks", filter=Q(tasks__deleted_at__isnull=True, tasks__column__name="Done")
            ),
        )
        .order_by("due_date", "id")
    )


COMMENTS_SHOWN = 100


def comments_of(task, before=None):
    """One page of up to COMMENTS_SHOWN comments, oldest first. `before` is a comment id: the page
    is the comments just before it, so every older comment can be reached. Returns
    (rows, older_cursor); older_cursor is the id to pass as `before` for the page before this one,
    or None when this page starts at the first comment."""
    from apps.tasks.models import TaskComment

    qs = TaskComment.objects.filter(task=task)
    if before is not None:
        qs = qs.filter(pk__lt=before)
    rows = list(qs.select_related("author").order_by("-pk")[: COMMENTS_SHOWN + 1])
    more = len(rows) > COMMENTS_SHOWN
    rows = rows[:COMMENTS_SHOWN]
    rows.reverse()
    return rows, (rows[0].pk if more and rows else None)


@transaction.atomic
def add_comment(user, task, body):
    """Any current member may comment on a task they can see. Plain text, trimmed."""
    from apps.tasks.models import COMMENT_MAX, TaskComment

    body = (body or "").strip()
    if not body:
        raise ValidationError("Write something before posting.")
    if len(body) > COMMENT_MAX:
        raise ValidationError(f"Comments can be up to {COMMENT_MAX} characters.")
    # Project row first (the same lock a removal takes), then judge membership on fresh data, so a
    # person removed a moment ago cannot land a comment after the removal.
    project = _lock_project(task.project)
    task = ProjectTask.objects.select_for_update().get(pk=task.pk)
    if task.deleted_at is not None or not _is_live_member(user, project):
        raise Http404
    _pause()
    c = TaskComment.objects.create(task=task, author=user, body=body)
    audit(user, "tasks.project.comment", "project_task", task.pk, comment=c.pk)
    return c


def _is_live_member(user, project):
    """Membership read as a locking (current) read after the project lock, so a removal committed a moment ago counts."""
    row = _row(project, user)
    return project.deleted_at is None and row is not None and row.removed_at is None and user.is_active


def _own_comment(user, task, comment_id):
    """Lock project, task and comment, then judge on fresh rows. Only the author, and only while
    still a member who can see the task; anyone else gets a 404 (no oracle)."""
    from apps.tasks.models import TaskComment

    project = _lock_project(task.project)
    task = ProjectTask.objects.select_for_update().get(pk=task.pk)
    if task.deleted_at is not None or not _is_live_member(user, project):
        raise Http404
    c = TaskComment.objects.select_for_update().filter(pk=comment_id, task=task, author=user).first()
    if c is None:
        raise Http404
    return task, c


@transaction.atomic
def edit_comment(user, task, comment_id, body):
    from django.utils import timezone

    from apps.tasks.models import COMMENT_MAX

    body = (body or "").strip()
    if not body:
        raise ValidationError("Write something before saving.")
    if len(body) > COMMENT_MAX:
        raise ValidationError(f"Comments can be up to {COMMENT_MAX} characters.")
    task, c = _own_comment(user, task, comment_id)
    if body != c.body:
        c.body = body
        c.edited_at = timezone.now()
        c.save(update_fields=["body", "edited_at"])
        audit(user, "tasks.project.comment_edit", "project_task", task.pk, comment=c.pk)
    return c


@transaction.atomic
def delete_comment(user, task, comment_id):
    task, c = _own_comment(user, task, comment_id)
    cid = c.pk
    c.delete()
    audit(user, "tasks.project.comment_delete", "project_task", task.pk, comment=cid)
