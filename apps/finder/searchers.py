"""Searchers for Tasks, Calendar and People. Each filters to what the person may see inside
its own query (so hidden rows never crowd out visible ones); the shared hook then runs can() on
every hit as a backstop. Matching is case-insensitive through Upper() because TiDB's default
collation is binary. Results are (type, object, title, url); the page shows only title and url."""

from django.db.models import Case, IntegerField, Q, Value, When
from django.db.models.functions import Upper

from apps.accounts.models import CustomUser
from apps.accounts.permissions import has_permission
from apps.core.foundation.permissions import register_policy
from apps.core.foundation.search import db_upper, rank_text, relevance

PERSON = "person"


def _like(field, query):
    return Upper(field), db_upper(query)


def _title_rank(name, needle):
    """Database ordering: the title classes 0 to 3 when the title matches, 4 when the match is only in another field,
    so notes-only rows never outrank (or crowd out of the row cap) a title match."""
    return Case(
        When(**{name + "__contains": needle}, then=relevance(name, needle)),
        default=Value(4), output_field=IntegerField(),
    )  # fmt: skip


def _in(name, needle):
    """1 when the database itself matched this field (same Upper() as the filter), so labels never depend on Python's
    different Unicode case rules."""
    return Case(When(**{name + "__contains": needle}, then=Value(1)), default=Value(0), output_field=IntegerField())


def _shown(title, in_title, label):
    """A hit that matched only in a field the title does not show would read as a title without the searched word.
    Say where it matched, using the database's own match flag. The title is untouched when the title matched."""
    return title if in_title else f"{title} (matched in {label})"


def search_tasks(user, query, limit):
    from apps.tasks.models import Project, ProjectMember, ProjectTask, Task

    needle = db_upper(query)
    # Notes are matched only for people who can read the notes on a page: the list owner (the list shows notes and the
    # edit page opens for the owner) and project leads (only leads reach the card edit form; the board shows titles only).
    # An assignee on someone else's list sees the title only, so a match on notes would reveal text they cannot read.
    mine = (
        Task.objects.annotate(_t=Upper("title"), _nt=Upper("notes"))
        .annotate(_it=_in("_t", needle))
        .filter(deleted_at__isnull=True, task_list__deleted_at__isnull=True)
        .filter(
            Q(_t__contains=needle) & (Q(task_list__owner=user) | Q(assignee=user))
            | Q(_nt__contains=needle) & Q(task_list__owner=user)
        )
        .select_related("task_list")
        .annotate(_rk=_title_rank("_t", needle))
        .order_by("_rk", "-id")[:limit]
    )
    found = []
    for t in mine:
        rk = rank_text(t.title, query) if t._it else 4
        url = f"/tasks/list/{t.task_list.public_id}/" if t.task_list.owner_id == user.pk else "/tasks/assigned/"
        found.append((rk, ("task", t, _shown(t.title, t._it, "notes"), url)))
    lead_projects = ProjectMember.objects.filter(person=user, removed_at__isnull=True, role=ProjectMember.LEAD).values("project_id")
    proj = (
        ProjectTask.objects.annotate(_t=Upper("title"), _nt=Upper("notes"))
        .annotate(_it=_in("_t", needle))
        .filter(deleted_at__isnull=True, project__deleted_at__isnull=True)
        .filter(
            Q(_t__contains=needle, project__members__person=user, project__members__removed_at__isnull=True)
            | Q(_nt__contains=needle, project_id__in=lead_projects)
        )
        .select_related("project")
        .annotate(_rk=_title_rank("_t", needle))
        .distinct()
        .order_by("_rk", "-id")[:limit]
    )
    for t in proj:
        rk = rank_text(t.title, query) if t._it else 4
        found.append((rk, ("project_task", t, _shown(t.title, t._it, "notes"), f"/tasks/projects/{t.project.public_id}/")))
    named = (
        Project.objects.annotate(_n=Upper("name"))
        .filter(_n__contains=needle, deleted_at__isnull=True)
        .filter(members__person=user, members__removed_at__isnull=True)
        .annotate(_rk=relevance("_n", needle))
        .distinct()
        .order_by("_rk", "-id")[:limit]
    )
    for p in named:
        found.append((rank_text(p.name, query), ("project", p, p.name, f"/tasks/projects/{p.public_id}/")))
    found.sort(key=lambda h: h[0])  # stable: equal rank keeps the order above
    for _, hit in found:
        yield hit


def search_events(user, query, limit):
    from apps.events.models import Event, Guest

    needle = db_upper(query)
    # Organizers and guests (the same people the event page opens for) can read location and description there.
    rows = (
        Event.objects.annotate(_t=Upper("title"), _lc=Upper("location"), _ds=Upper("description"))
        .annotate(_it=_in("_t", needle), _il=_in("_lc", needle))
        .filter(Q(_t__contains=needle) | Q(_lc__contains=needle) | Q(_ds__contains=needle), status=Event.CONFIRMED)
        .filter(Q(organizer=user) | Q(pk__in=Guest.objects.filter(person=user).values("event_id")))
        .annotate(_rk=_title_rank("_t", needle))
        .order_by("_rk", "-start_utc")[:limit]
    )
    for e in rows:
        yield ("event", e, _shown(e.title, e._it, "location" if e._il else "description"), f"/calendar/event/{e.public_id}/")


def search_people(user, query, limit):
    """Name and employee ID only (never phone, email or emergency contact). Build default:
    anyone who can open the directory can find any active or onboarding person."""
    if not has_permission(user, "accounts.user.view"):
        return
    needle = db_upper(query)
    rows = (
        CustomUser.objects.annotate(_n=Upper("full_name"), _i=Upper("employee_id"))
        .filter(Q(_n__contains=needle) | Q(_i__contains=needle))
        .filter(status__in=[CustomUser.Status.ACTIVE, CustomUser.Status.ONBOARDING])
        .annotate(_rk=relevance("_n", needle, also_exact="_i"))
        .order_by("_rk", "employee_id")[:limit]
    )
    for p in rows:
        yield (
            PERSON,
            p,
            f"{p.full_name} ({p.employee_id})",
            f"/directory/profile/{p.employee_id}/",
        )


def _project_task_policy(user, action, t):
    from apps.tasks.projects import can_view

    return action == "view" and t.deleted_at is None and can_view(user, t.project)


def _project_policy(user, action, p):
    from apps.tasks.projects import can_view

    return action == "view" and can_view(user, p)


def search_posts(user, query, limit):
    """Work log and feed post titles. Visibility is the posts module's own rule (list_posts_for_user), the
    same one the post page uses, applied inside the query."""
    from django.urls import reverse

    from apps.posts.selectors import list_posts_for_user

    needle = db_upper(query)
    qs = (
        list_posts_for_user(user)
        .annotate(_t=Upper("title"))
        .filter(_t__contains=needle)
        .annotate(_rk=relevance("_t", needle))
        .order_by("_rk", "-id")[:limit]
    )
    for p in qs:
        yield ("post", p, p.title, reverse("posts:detail", args=[p.pk]))


def _post_policy(user, action, p):
    from apps.posts.selectors import list_posts_for_user

    return action == "view" and list_posts_for_user(user).filter(pk=p.pk).exists()


def _event_policy(user, action, e):
    from apps.events.models import Event, Guest

    if action != "view" or e.status == Event.CANCELLED:
        return False
    return e.organizer_id == user.pk or Guest.objects.filter(event=e, person=user).exists()


def _person_policy(user, action, p):
    return (
        action == "view"
        and has_permission(user, "accounts.user.view")
        and p.status in (CustomUser.Status.ACTIVE, CustomUser.Status.ONBOARDING)
    )


CHAT_SNIPPET = 80


def search_chat(user, query, limit):
    """Chat message text, only in conversations the person is an active member of (the same rule the
    conversation page uses). The title is the conversation label and the start of the message."""
    from django.urls import reverse

    from apps.chat.models import Member, Message, Space

    from apps.chat.services import _live

    if _live(user.pk) is None:  # the chat page's own gate: active and not suspended/exited
        return
    needle = db_upper(query)
    mine = Member.objects.filter(person=user, left_at__isnull=True).values("space_id")
    rows = (
        Message.objects.annotate(_b=Upper("body"))
        .filter(_b__contains=needle, space_id__in=mine)
        .select_related("space")
        .annotate(_rk=relevance("_b", needle))
        .order_by("_rk", "-id")[:limit]
    )
    for m in rows:
        sp = m.space
        if sp.kind == Space.DM:
            other = (
                Member.objects.filter(space=sp).exclude(person=user).select_related("person").first()
            )
            label = other.person.full_name if other else "Direct message"
        else:
            label = sp.name
        text = " ".join(m.body.split())
        if len(text) > CHAT_SNIPPET:
            text = text[:CHAT_SNIPPET].rstrip() + "..."
        if m.thread_root_seq:
            url = reverse("chat:thread", args=[sp.public_id, m.thread_root_seq])
        else:
            url = reverse("chat:space", args=[sp.public_id])
        yield ("chat_message", m, f"{label}: {text}", url)


def _chat_policy(user, action, m):
    from apps.chat.models import Member
    from apps.chat.services import _live

    return (
        action == "view"
        and _live(user.pk) is not None
        and Member.objects.filter(space_id=m.space_id, person=user, left_at__isnull=True).exists()
    )


def register_all():
    from apps.core.foundation.search import register_searcher

    register_policy("project_task", _project_task_policy)
    register_policy("project", _project_policy)
    register_policy("event", _event_policy)
    register_policy("post", _post_policy)
    register_policy("chat_message", _chat_policy)
    register_policy(PERSON, _person_policy)
    register_searcher("tasks", search_tasks)
    register_searcher("calendar", search_events)
    register_searcher("people", search_people)
    register_searcher("posts", search_posts)
    register_searcher("chat", search_chat)
