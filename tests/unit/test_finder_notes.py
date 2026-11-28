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
def test_title_match_keeps_plain_title_and_ranks_before_a_notes_only_match():
    a = _u("SN-C")
    tl = ts.create_list(a, "Mine")
    ts.create_task(a, tl, "Aardvark notes only", notes="has the word llama inside")
    ts.create_task(a, tl, "Llama title", notes="llama too")
    body = _body(a, "llama")
    assert "Llama title" in body and "Llama title (matched" not in body
    assert body.index("Llama title") < body.index("Aardvark notes only (matched in notes)")


@pytest.mark.django_db
def test_deleted_task_notes_are_not_found():
    a = _u("SN-D")
    tl = ts.create_list(a, "Mine")
    t = ts.create_task(a, tl, "Gone soon", notes="wombat inside")
    assert "Gone soon" in _body(a, "wombat")
    ts.delete_task(a, t)
    assert "Gone soon" not in _body(a, "wombat")
