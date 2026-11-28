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


def test_multiline_bio_posted_as_crlf_is_stored_as_lf_and_a_repeat_is_a_noop(people):
    admin, boss, emp, oth = people
    r = _c(emp).post(_url(emp), {"bio": "line one\r\nline two\rline three"}, follow=True)
    assert b"Profile saved." in r.content
    assert EmployeeProfile.objects.get(user=emp).bio == "line one\nline two\nline three"
    r = _c(emp).post(_url(emp), {"bio": "line one\r\nline two\r\nline three"}, follow=True)
    assert b"Nothing changed." in r.content and AuditLog.objects.filter(action="directory.profile_updated").count() == 1


def test_new_profiles_have_no_generated_location_and_the_old_default_is_labelled_not_erased(people):
    from apps.directory.models import OLD_LOCATION_DEFAULT

    admin, boss, emp, oth = people
    p = EmployeeProfile.objects.create(user=emp)
    assert p.location == ""
    page = _c(emp).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert "hasn't been confirmed here" not in page
    EmployeeProfile.objects.filter(user=emp).update(location=OLD_LOCATION_DEFAULT)  # a row written before this change
    page = _c(emp).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert "This matches the old default location and hasn't been confirmed here." in page and "This location is correct" in page and f'value="{OLD_LOCATION_DEFAULT}"' in page  # shown, not erased
    # someone who saved a different place is never labelled; nobody else's value is touched by a bulk rule
    _c(emp).post(_url(emp), {"location": "Pune"}, follow=True)
    page = _c(emp).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()
    assert "hasn't been confirmed here" not in page and 'value="Pune"' in page
    # saving the same words without ticking the box confirms nothing; ticking it does
    EmployeeProfile.objects.filter(user=emp).update(location=OLD_LOCATION_DEFAULT)
    AuditLog.objects.filter(action="directory.profile_updated").delete()
    show = lambda: _c(emp).get(reverse("directory:profile", args=[emp.employee_id])).content.decode()  # noqa: E731
    assert "hasn't been confirmed here" in show()
    r = _c(emp).post(_url(emp), {"location": OLD_LOCATION_DEFAULT}, follow=True)
    assert b"Nothing changed." in r.content and "hasn't been confirmed here" in show()
    r = _c(emp).post(_url(emp), {"location": OLD_LOCATION_DEFAULT, "confirm_location": "yes"}, follow=True)
    assert b"Profile saved." in r.content and "hasn't been confirmed here" not in show()
    assert EmployeeProfile.objects.get(user=emp).location == OLD_LOCATION_DEFAULT  # value kept
    # an empty location cannot be "confirmed"
    EmployeeProfile.objects.filter(user=emp).update(location="")
    assert b"Nothing changed." in _c(emp).post(_url(emp), {"location": "", "confirm_location": "yes"}, follow=True).content
    # the start date line never says Permanent for a missing date
    page = show()
    assert "Permanent" not in page and "Not recorded" in page


@pytest.mark.django_db(transaction=True)
def test_first_profile_save_by_two_requests_makes_one_profile(monkeypatch):
    from tests.unit.test_drive_services import _threads
    from tests.unit.test_tasks_projects import _need_mysql

    _need_mysql()
    from apps.directory import services

    emp = _emp("PE-RACE", "Race Person")
    out = _threads([lambda: services.save_employee_profile(emp, {"phone": "1"}, emp), lambda: services.save_employee_profile(emp, {"bio": "b"}, emp)])
    assert out == ["ok", "ok"] and EmployeeProfile.objects.filter(user=emp).count() == 1, out
