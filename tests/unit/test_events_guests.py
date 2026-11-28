import datetime as dt

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.core.models import AuditLog, Notification
from apps.events import services as es
from apps.events.models import Event, Guest

IST = "Asia/Kolkata"
D = dt.datetime
HOST = "app.salowtech.com"


def _u(eid, status="active"):
    return CustomUser.objects.create(employee_id=eid, full_name=f"{eid} Person", email=f"{eid.lower()}@salowtech.com", role="employee", status=status, is_active=True)


def _c(u):
    c = Client(HTTP_HOST=HOST)
    c.force_login(u)
    return c


def _ev(org, guests=(), title="Budget review"):
    return es.create_event(org, title, D(2026, 12, 3, 10), D(2026, 12, 3, 11), IST, [g.pk for g in guests])


@pytest.mark.django_db
def test_organizer_adds_guests_each_new_guest_gets_one_notice_and_sees_the_event():
    org, g1, g2, x = _u("GA-O"), _u("GA-1"), _u("GA-2"), _u("GA-X")
    ev = _ev(org, [g1])
    assert _c(g2).get(reverse("events:detail", args=[ev.public_id])).status_code == 404
    r = _c(org).post(reverse("events:add_guests", args=[ev.public_id]), {"guests": "ga-2, GA-1, GA-O"}, follow=True)
    assert b"1 guest added." in r.content and b"written for each" in r.content  # g1 already a guest, the organizer is skipped
    assert sorted(Guest.objects.filter(event=ev).values_list("person__employee_id", flat=True)) == ["GA-1", "GA-2"]
    notes = Notification.objects.filter(user=g2)
    assert notes.count() == 1 and "Budget review" not in notes[0].title and Notification.objects.filter(user=g1).count() == 1  # g1 only got the create notice
    assert Notification.objects.filter(user=x).count() == 0 and Notification.objects.filter(user=org).count() == 0
    assert _c(g2).get(reverse("events:detail", args=[ev.public_id])).status_code == 200
    ev.refresh_from_db()
    assert AuditLog.objects.filter(action="events.guests_added").count() == 1


@pytest.mark.django_db
def test_add_guests_refusals_nothing_changes():
    org, g1, off = _u("GB-O"), _u("GB-1"), _u("GB-OFF", "suspended")
    ev = _ev(org, [g1])
    url = reverse("events:add_guests", args=[ev.public_id])
    for raw, msg in (("", b"Enter the employee ID"), ("GB-OFF", b"Some guests could not be added"), ("NOBODY", b"Some guests could not be added"), ("GB-1", b"already guests")):
        r = _c(org).post(url, {"guests": raw}, follow=True)
        assert msg in r.content, raw
    assert Guest.objects.filter(event=ev).count() == 1
    big = ",".join(f"ID{i}" for i in range(60))
    assert b"At most 50 guests" in _c(org).post(url, {"guests": big}, follow=True).content
    # only the organizer: a guest and a stranger get 404 and nothing is written
    for who in (g1, _u("GB-X")):
        assert _c(who).post(url, {"guests": "GB-O"}).status_code == 404
        assert _c(who).post(reverse("events:remove_guest", args=[ev.public_id]), {"person": g1.pk}).status_code == 404
    assert Guest.objects.filter(event=ev).count() == 1
    assert _c(org).get(url).status_code == 405
    es.cancel_event(org, ev.public_id)
    assert b"A cancelled event cannot be changed." in _c(org).post(url, {"guests": "GB-1"}, follow=True).content
    with pytest.raises(ValidationError):
        es.add_guests(org, ev.public_id, [_u("GB-LATE").pk])
    with pytest.raises(ValidationError):
        es.remove_guest(org, ev.public_id, g1.pk)
    assert Guest.objects.filter(event=ev).count() == 1


@pytest.mark.django_db
def test_remove_guest_drops_the_row_and_access_and_notifies_nobody():
    org, g1, g2 = _u("GR-O"), _u("GR-1"), _u("GR-2")
    ev = _ev(org, [g1, g2])
    Guest.objects.filter(event=ev, person=g1).update(response="accepted")
    before = Notification.objects.count()
    url = reverse("events:remove_guest", args=[ev.public_id])
    r = _c(org).post(url, {"person": g1.pk}, follow=True)
    assert b"Guest removed." in r.content
    assert not Guest.objects.filter(event=ev, person=g1).exists() and Guest.objects.filter(event=ev, person=g2).exists()
    assert Notification.objects.count() == before  # nobody told
    c1 = _c(g1)
    assert c1.get(reverse("events:detail", args=[ev.public_id])).status_code == 404
    assert c1.post(reverse("events:respond", args=[ev.public_id]), {"response": "accepted"}).status_code == 404
    assert "Budget review" not in c1.get(reverse("events:home")).content.decode()
    assert b"That person is not a guest." in _c(org).post(url, {"person": g1.pk}, follow=True).content
    assert _c(org).post(url, {"person": "abc"}).status_code == 404
    assert AuditLog.objects.filter(action="events.guest_removed").count() == 1
    # the organizer cannot be removed as a guest (they are not one)
    assert b"That person is not a guest." in _c(org).post(url, {"person": org.pk}, follow=True).content
    # added again later: a fresh row, not the old answer
    es.add_guests(org, ev.public_id, [g1.pk])
    assert Guest.objects.get(event=ev, person=g1).response == "needs_action"


@pytest.mark.django_db
def test_detail_page_shows_the_controls_to_the_organizer_only_with_the_consequence_note():
    org, g1 = _u("GD-O"), _u("GD-1")
    ev = _ev(org, [g1])
    page = _c(org).get(reverse("events:detail", args=[ev.public_id])).content.decode()
    assert "Add guests" in page and 'aria-label="Remove guest GD-1"' in page and "A guest you remove is not notified" in page
    gp = _c(g1).get(reverse("events:detail", args=[ev.public_id])).content.decode()
    assert "Add guests" not in gp and "Remove guest" not in gp
    es.cancel_event(org, ev.public_id)
    assert "Add guests" not in _c(org).get(reverse("events:detail", args=[ev.public_id])).content.decode()


def _plain_guest_ids(ev):
    return set(Guest.objects.filter(event=ev).values_list("person_id", flat=True))  # the control: a snapshot read


@pytest.mark.django_db
def test_database_failure_in_a_notice_rolls_everything_back_and_says_so(monkeypatch):
    from django.db import DatabaseError

    org, g1 = _u("GF-O"), _u("GF-1")
    ev = _ev(org)

    def boom(*a, **k):
        raise DatabaseError("simulated")

    monkeypatch.setattr(es, "notify", boom)
    r = _c(org).post(reverse("events:add_guests", args=[ev.public_id]), {"guests": "GF-1"}, follow=True)
    assert r.status_code == 200 and b"Nothing was changed. Try again in a moment." in r.content
    assert not Guest.objects.filter(event=ev).exists() and not AuditLog.objects.filter(action="events.guests_added").exists()


@pytest.mark.django_db
def test_other_notice_failure_is_counted_not_claimed(monkeypatch):
    org, g1, g2 = _u("GN-O"), _u("GN-1"), _u("GN-2")
    ev = _ev(org)
    real = es.notify

    def flaky(user, *a, **k):
        if user.pk == g1.pk:
            raise RuntimeError("simulated")
        return real(user, *a, **k)

    monkeypatch.setattr(es, "notify", flaky)
    r = _c(org).post(reverse("events:add_guests", args=[ev.public_id]), {"guests": "GN-1, GN-2"}, follow=True)
    assert b"2 guests added." in r.content and b"written for 1 of them" in r.content and b"written for each" not in r.content
    assert Guest.objects.filter(event=ev).count() == 2 and Notification.objects.filter(user=g2).count() == 1 and Notification.objects.filter(user=g1).count() == 0


@pytest.mark.django_db
def test_duplicate_row_from_a_stale_read_is_a_message_not_a_500(monkeypatch):
    org, g1 = _u("GU-O"), _u("GU-1")
    ev = _ev(org, [g1])
    monkeypatch.setattr(es, "_current_guest_ids", lambda e: set())  # pretend the read missed the existing row
    r = _c(org).post(reverse("events:add_guests", args=[ev.public_id]), {"guests": "GU-1"}, follow=True)
    assert r.status_code == 200 and b"Someone just added some of those people" in r.content
    assert Guest.objects.filter(event=ev).count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("locked", [True, False])
def test_race_two_adds_at_the_cap_only_one_fits(monkeypatch, locked):
    import threading

    from django.db import connection

    from tests.unit.test_drive_services import _threads
    from tests.unit.test_events import _plain_lock

    if connection.vendor == "sqlite":
        pytest.skip("row locks are only meaningful on the TiDB/MySQL backend")
    if not locked:  # the control removes the event lock and the locking guest read together
        monkeypatch.setattr(es, "_lock_event", _plain_lock)
        monkeypatch.setattr(es, "_current_guest_ids", _plain_guest_ids)
    org = _u(f"GC-O{locked}")
    ev = _ev(org, [_u(f"GC-{i}{locked}") for i in range(es.MAX_GUESTS - 1)])
    a, b = _u(f"GC-A{locked}"), _u(f"GC-B{locked}")
    barrier = threading.Barrier(2)

    def pause():
        try:
            barrier.wait(timeout=1.5 if locked else 10)  # both passed the cap check
        except threading.BrokenBarrierError:
            pass  # locked: the other side is held at the row lock

    monkeypatch.setattr(es, "_pause", pause)
    out = _threads([lambda: es.add_guests(org, ev.public_id, [a.pk]), lambda: es.add_guests(org, ev.public_id, [b.pk])])
    n = Guest.objects.filter(event=ev).count()
    if locked:
        assert sorted(out) == ["ok", "refused:ValidationError"] and n == es.MAX_GUESTS, (out, n)
    else:
        assert n == es.MAX_GUESTS + 1, (out, n)  # the control: both got in, past the cap


@pytest.mark.django_db
def test_guest_table_really_has_the_unique_event_person_constraint():
    """Read from the live database (TiDB in the real run), not from the migration file."""
    from django.db import connection

    with connection.cursor() as cur:
        cons = connection.introspection.get_constraints(cur, Guest._meta.db_table)
    assert any(c["unique"] and c["columns"] == ["event_id", "person_id"] for c in cons.values()), cons
