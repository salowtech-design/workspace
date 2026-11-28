import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.core.models import AuditLog
from apps.directory.models import EmployeeProfile
from tests.unit.test_directory import _emp

HOST = "app.salowtech.com"


def _c(u):
    c = Client(HTTP_HOST=HOST)
    c.force_login(u)
    return c


def _url(u):
    return reverse("directory:edit_profile", args=[u.employee_id])


@pytest.fixture
def people(db):
    return (
        _emp("PE-ADM", "Admin Person", CustomUser.Role.ADMIN),
        _emp("PE-BOSS", "Boss Person", CustomUser.Role.MANAGER),
        _emp("PE-EMP", "Worker Person"),
        _emp("PE-OTH", "Other Person"),
    )


def test_person_edits_own_profile_and_it_is_audited_without_values(people):
    admin, boss, emp, oth = people
    r = _c(emp).post(_url(emp), {"phone": " 555 0101 ", "emergency_contact": "Mum 555 0202", "bio": "Hello\nthere", "location": "Pune"}, follow=True)
    assert b"Profile saved." in r.content
    p = EmployeeProfile.objects.get(user=emp)
    assert (p.phone, p.emergency_contact, p.bio, p.location) == ("555 0101", "Mum 555 0202", "Hello\nthere", "Pune")
    ev = AuditLog.objects.filter(action="directory.profile_updated").get()
    assert sorted(ev.payload_summary["updated_fields"]) == ["bio", "emergency_contact", "location", "phone"]
    assert "555" not in str(ev.payload_summary) and "Mum" not in str(ev.payload_summary)
    # the same save again changes nothing and writes no second audit entry
    r = _c(emp).post(_url(emp), {"phone": "555 0101", "location": "Pune"}, follow=True)
    assert b"Nothing changed." in r.content and AuditLog.objects.filter(action="directory.profile_updated").count() == 1


def test_others_cannot_edit_and_managers_see_values_but_have_no_form(people):
    admin, boss, emp, oth = people
    EmployeeProfile.objects.update_or_create(user=emp, defaults={"phone": "555 0101", "emergency_contact": "Mum"})
    for who in (oth, boss):
        r = _c(who).post(_url(emp), {"phone": "hacked"}, follow=True)
        assert b"You can edit only your own profile." in r.content
    assert EmployeeProfile.objects.get(user=emp).phone == "555 0101"
    page = _c(boss).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert "555 0101" in page and "Save profile" not in page  # existing rule: managers read phone and emergency contact
    page = _c(oth).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert "555 0101" not in page and "Save profile" not in page  # a peer sees neither the value nor a form
    own = _c(emp).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert 'value="555 0101"' in own and "Save profile" in own and "Designation" not in own
    assert _c(emp).get(_url(emp)).status_code == 405  # POST only


def test_designation_is_admin_only_and_limits_and_control_characters_are_refused(people):
    admin, boss, emp, oth = people
    r = _c(emp).post(_url(emp), {"designation": "CEO"}, follow=True)
    assert b"You can edit only your own profile." not in r.content  # form for self never offers it: field ignored
    assert not EmployeeProfile.objects.filter(user=emp, designation="CEO").exists()
    r = _c(admin).post(_url(emp), {"designation": "Engineer"}, follow=True)
    assert b"Profile saved." in r.content and EmployeeProfile.objects.get(user=emp).designation == "Engineer"
    own = _c(admin).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert "Designation" in own
    for bad, msg in (({"phone": "1" * 33}, b"Phone can be up to 32"), ({"bio": "x" * 501}, b"Bio can be up to 500"), ({"location": "a\x00b"}, b"Location has characters"), ({"phone": "a\nb"}, b"Phone has characters")):
        before = EmployeeProfile.objects.get(user=emp).__dict__.copy()
        r = _c(emp).post(_url(emp), bad, follow=True)
        assert msg in r.content, bad
        after = EmployeeProfile.objects.get(user=emp)
        assert (after.phone, after.bio, after.location) == (before["phone"], before["bio"], before["location"])


def test_anonymous_edit_goes_to_sign_in(people):
    admin, boss, emp, oth = people
    r = Client(HTTP_HOST=HOST).post(_url(emp), {"phone": "x"})
    assert r.status_code == 302 and "login" in r["Location"].lower()
    assert not EmployeeProfile.objects.filter(user=emp, phone="x").exists()
