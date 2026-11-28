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
    assert b"1 guest added." in r.content  # g1 already a guest, the organizer is skipped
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
