"""Unified search reaches task and project-task notes and event location and description, for the same
people who could already see the item, with the place of the match named, and title matches ranked first."""
import datetime as dt

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.events import services as es
from apps.tasks import projects as pj
from apps.tasks import services as ts

HOST = "app.salowtech.com"


def _u(eid):
    return CustomUser.objects.create(
        employee_id=eid, full_name=f"Person {eid}", email=f"{eid.lower()}@salowtech.com",
        role="employee", status="active", is_active=True,
    )  # fmt: skip


def _titles(u, q, scope=""):
    c = Client(HTTP_HOST=HOST)
    c.force_login(u)
    r = c.get(reverse("finder:search"), {"q": q, "in": scope, "format": "json"})
    assert r.status_code == 200
    return r.json()


def _body(u, q):
    c = Client(HTTP_HOST=HOST)
    c.force_login(u)
    return c.get(reverse("finder:search"), {"q": q}).content.decode().split("are not part of search yet.", 1)[1]


@pytest.mark.django_db
def test_notes_location_description_found_by_owner_only_and_match_place_named():
    a, b = _u("SN-A"), _u("SN-B")
    tl = ts.create_list(a, "Mine")
    ts.create_task(a, tl, "Plain title", notes="remember the Marmoset invoice")
    ts.create_task(b, ts.create_list(b, "Theirs"), "Other", notes="Marmoset secret of b")
    p = pj.create_project(a, "Proj")
    pj.add_task(a, p, p.columns.first().pk, "Card", notes="marmoset in project card")
    D = dt.datetime
    es.create_event(a, "Weekly sync", D(2026, 12, 1, 10), D(2026, 12, 1, 11), "Asia/Kolkata", location="Marmoset room", description="agenda")
    es.create_event(a, "Planning", D(2026, 12, 2, 10), D(2026, 12, 2, 11), "Asia/Kolkata", description="bring the MARMOSET deck")
    es.create_event(b, "Private", D(2026, 12, 2, 12), D(2026, 12, 2, 13), "Asia/Kolkata", description="marmoset private b")
    body = _body(a, "marmoset")
    for want in ("Plain title (matched in notes)", "Card (matched in notes)", "Weekly sync (matched in location)", "Planning (matched in description)"):
        assert want in body, want
    assert "secret of b" not in body and "Other" not in body and "Private" not in body
    other = _body(b, "marmoset")
    assert "Other (matched in notes)" in other and "Private (matched in description)" in other and "Plain title" not in other and "Weekly sync" not in other


@pytest.mark.django_db
def test_title_match_keeps_plain_title_and_ranks_before_a_newer_notes_only_match():
    a = _u("SN-C")
    tl = ts.create_list(a, "Mine")
    ts.create_task(a, tl, "Big llama title", notes="llama too")  # older, title matches inside a later word
    for i in range(3):  # newer rows that match only in notes: a "newest first" order would put them in front
        ts.create_task(a, tl, f"Aardvark {i}", notes="has the word llama inside")
    body = _body(a, "llama")
    assert "Big llama title" in body and "Big llama title (matched" not in body
    assert body.index("Big llama title") < body.index("Aardvark 0 (matched in notes)")
    from apps.finder.searchers import search_tasks

    got = [h[2] for h in search_tasks(a, "llama", 2)]  # the row cap must keep the title match, not cut it
    assert got[0] == "Big llama title" and len(got) == 2


@pytest.mark.django_db
def test_assignee_sees_title_matches_but_not_notes_matches_on_someone_elses_list():
    from apps.finder.searchers import search_tasks

    a, b = _u("SN-E"), _u("SN-F")
    t1 = ts.create_task(a, ts.create_list(a, "Mine"), "Walrus errand", notes="plain")
    t2 = ts.create_task(a, ts.create_list(a, "Mine2"), "Plain errand", notes="walrus in the notes")
    ts.assign(a, t1, b)
    ts.assign(a, t2, b)
    assert [h[2] for h in search_tasks(b, "walrus", 10)] == ["Walrus errand"]  # the assignee's page shows no notes
    assert sorted(h[2] for h in search_tasks(a, "walrus", 10)) == ["Plain errand (matched in notes)", "Walrus errand"]


@pytest.mark.django_db
def test_project_card_notes_match_only_for_leads_not_members_removed_members_or_deleted_projects():
    from django.utils import timezone

    from apps.finder.searchers import search_tasks
    from apps.tasks.models import ProjectMember

    lead, member, gone, stranger = _u("SN-G"), _u("SN-H"), _u("SN-I"), _u("SN-J")
    p = pj.create_project(lead, "Board")
    pj.add_task(lead, p, p.columns.first().pk, "Card one", notes="ocelot detail")
    ProjectMember.objects.create(project=p, person=member, role="member", added_by=lead)
    ProjectMember.objects.create(project=p, person=gone, role="lead", added_by=lead, removed_at=timezone.now())
    names = lambda u: [h[2] for h in search_tasks(u, "ocelot", 10)]
    assert names(lead) == ["Card one (matched in notes)"]
    assert names(member) == [] and names(gone) == [] and names(stranger) == []  # the board shows the member titles only
    assert [h[2] for h in search_tasks(member, "card one", 10)] == ["Card one"]  # titles still found
    p.deleted_at = timezone.now()
    p.save()
    assert names(lead) == [] and [h[2] for h in search_tasks(lead, "card one", 10)] == []


@pytest.mark.django_db
def test_deleted_list_and_cancelled_event_and_guest_audience():
    from apps.finder.searchers import search_events, search_tasks

    a, g, x = _u("SN-K"), _u("SN-L"), _u("SN-M")
    tl = ts.create_list(a, "Mine")
    ts.create_task(a, tl, "Listed", notes="tapir note")
    D = dt.datetime
    ev = es.create_event(a, "Guesty", D(2026, 12, 3, 10), D(2026, 12, 3, 11), "Asia/Kolkata", guest_ids=[g.pk], location="Tapir hall", description="tapir plans")
    ev2 = es.create_event(a, "Soon cancelled", D(2026, 12, 4, 10), D(2026, 12, 4, 11), "Asia/Kolkata", guest_ids=[g.pk], description="tapir later")
    ev_names = lambda u: sorted(h[2] for h in search_events(u, "tapir", 10))
    assert ev_names(a) == ["Guesty (matched in location)", "Soon cancelled (matched in description)"]
    assert ev_names(g) == ev_names(a)  # a guest opens the page that shows both fields
    assert ev_names(x) == []
    es.cancel_event(a, ev2.public_id)
    assert ev_names(a) == ["Guesty (matched in location)"] and ev_names(g) == ["Guesty (matched in location)"]
    assert [h[2] for h in search_tasks(a, "tapir", 10)] == ["Listed (matched in notes)"]
    ts.delete_list(a, tl)
    assert list(search_tasks(a, "tapir", 10)) == []


@pytest.mark.django_db
def test_deleted_task_notes_are_not_found():
    a = _u("SN-D")
    tl = ts.create_list(a, "Mine")
    t = ts.create_task(a, tl, "Gone soon", notes="wombat inside")
    assert "Gone soon" in _body(a, "wombat")
    ts.delete_task(a, t)
    assert "Gone soon" not in _body(a, "wombat")


@pytest.mark.django_db
def test_label_follows_the_database_match_not_python_case_rules():
    """The suffix comes from the database's own match flag. A title the database matched keeps a plain title even when
    Python's upper() would treat the characters differently (dotless i, sharp s), and an assignee never gets a notes label."""
    from apps.finder.searchers import search_tasks

    a, b = _u("SN-N"), _u("SN-O")
    t = ts.create_task(a, ts.create_list(a, "Mine"), "Stra\u00dfe plan", notes="x")
    ts.assign(a, t, b)
    # Existing limit, not new: the search word is upper-cased by Python and the column by the database, so a sharp s
    # does not match itself. What matters here is that no hit ever claims a notes match it did not have.
    for q in ("stra\u00dfe", "strasse", "STRASSE"):
        for u in (a, b):
            assert all("(matched in notes)" not in h[2] for h in search_tasks(u, q, 5)), q
    assert [h[2] for h in search_tasks(b, "plan", 5)] == ["Stra\u00dfe plan"]
    assert [h[2] for h in search_tasks(a, "plan", 5)] == ["Stra\u00dfe plan"]


@pytest.mark.django_db
def test_words_with_characters_python_and_the_database_upper_case_differently_find_themselves():
    """Measured on real TiDB 8.5.1: UPPER keeps sharp s, ligature fi, n-with-apostrophe and the Greek iota-subscript letters
    in a form that differs from Python's str.upper(), so the search word is upper-cased by the database too."""
    from apps.core.foundation.search import db_upper
    from apps.finder.searchers import search_events, search_tasks

    a = _u("SN-P")
    tl = ts.create_list(a, "Mine")
    words = ["Stra\u00dfe", "STRA\u1e9eE", "\ufb01sh", "\u1f80lpha", "\u0149word", "caf\u00e9", "\u0130stanbul", "Ordinary"]
    for w in words:
        ts.create_task(a, tl, f"{w} plan", notes="x")
    D = dt.datetime
    es.create_event(a, "Fu\u00dfball", D(2026, 12, 5, 10), D(2026, 12, 5, 11), "Asia/Kolkata")
    assert db_upper("stra\u00dfe") == "STRA\u00dfE" and db_upper("abc") == "ABC" and db_upper("stra\u1e9ee") == "STRA\u1e9eE"
    for w in words:
        for q in (w, w.lower(), w.upper()):
            got = [h[2] for h in search_tasks(a, q, 20)]
            if db_upper(q) in db_upper(f"{w} plan"):  # what the database itself says is a match must be found
                assert f"{w} plan" in got, (w, q, got)
    for q in ("stra\u00dfe", "STRA\u00dfE", "\ufb01sh", "\u1f80lpha", "\u0149word", "STRA\u1e9eE", "stra\u1e9ee"):
        assert any(h[2].lower().startswith(q.lower()[:3]) for h in search_tasks(a, q, 20)), q
    assert [h[2] for h in search_events(a, "fu\u00dfball", 5)] == ["Fu\u00dfball"]


@pytest.mark.django_db
def test_directory_and_feed_filters_find_a_sharp_s_word_with_the_database_upper_case():
    from apps.directory.selectors import search_directory
    from apps.posts import services as ps
    from apps.posts.selectors import list_posts_for_user

    a = _u("SN-Q")
    CustomUser.objects.filter(pk=a.pk).update(full_name="Gro\u00dfmann Test")
    a.refresh_from_db()
    assert [u.employee_id for u in search_directory(a, query="gro\u00dfmann")] == ["SN-Q"]
    assert [u.employee_id for u in search_directory(a, query="GRO\u00dfMANN")] == ["SN-Q"]
    ps.create_post(author=a, title="Stra\u00dfe report", content="plain body")
    got = [p.title for p in list_posts_for_user(a, search="stra\u00dfe")]
    assert got == ["Stra\u00dfe report"]
