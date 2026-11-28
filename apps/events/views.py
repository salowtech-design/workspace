import datetime as dt
import logging
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.functions import Upper
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.foundation.throttle import throttled
from apps.events import recurrence as rec
from apps.events import services as es
from apps.events.models import Guest

DEFAULT_TZ = "Asia/Kolkata"  # build default, the site's configured zone
WRITE_LIMIT = 30  # changes per person per minute
AGENDA_DAYS = 30
PAGE_OCC = 20  # occurrences listed per page on a series detail


def _typed(post, date_only):
    """What a form is shown again with after an error or a stale save: exactly what the person typed. For date boxes only the date part is kept
    (a date box cannot hold a time, and the browser would blank it); nothing is moved, so the last day is never turned into the exclusive end."""
    out = post.dict()
    if date_only:
        for k in ("start", "end"):
            out[k] = (out.get(k) or "")[:10]
    return out


def _dt(raw, all_day=False):
    """Date and time from a datetime-local box. An all-day event takes a plain date (its date box) and also still accepts a full
    date and time (a browser without script keeps the date and time boxes), where the time is ignored."""
    raw = (raw or "").strip()
    if all_day:
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M"):
            try:
                return dt.datetime.strptime(raw, fmt)
            except ValueError:
                continue
        raise ValidationError("Enter the first and last day as dates.") from None
    try:
        return dt.datetime.strptime(raw, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValidationError("Enter the start and end as date and time.") from None


def _ids_to_pks(raw):
    """Employee IDs, comma separated, to user pks. An unknown ID is an error, not skipped."""
    ids = [p.strip().upper() for p in (raw or "").replace("\n", ",").split(",") if p.strip()]
    if len(ids) > es.MAX_GUESTS:
        raise ValidationError(f"At most {es.MAX_GUESTS} guests.")
    User = get_user_model()
    found = dict(
        User.objects.annotate(u=Upper("employee_id")).filter(u__in=ids).values_list("u", "pk")
    )
    missing = [i for i in ids if i not in found]
    if missing:
        raise ValidationError(es.GUEST_ERROR)
    return [found[i] for i in ids]


def _rule_from(post):
    """Repeat fields from the new-event form (server side validation is in the service)."""
    freq = (post.get("freq") or "").strip()
    if not freq:
        return None
    until = (post.get("until") or "").strip()
    try:
        until_d = dt.datetime.strptime(until, "%Y-%m-%d").date() if until else None
    except ValueError:
        raise ValidationError("Enter the end date as a date.") from None
    try:
        wds = [int(w) for w in post.getlist("weekday")]
    except ValueError:
        raise ValidationError("Unknown weekday.") from None
    return {
        "freq": freq,
        "interval": post.get("interval") or 1,
        "weekdays": wds,
        "count": (post.get("count") or "").strip() or None,
        "until": until_d,
    }


FREQ_CHOICES = (("daily", "Every day"), ("weekly", "Every week"), ("monthly", "Every month"))
WEEKDAY_CHOICES = tuple(enumerate("Mon Tue Wed Thu Fri Sat Sun".split()))


def _limited(request):
    if throttled(request.user, "events-write", WRITE_LIMIT):
        messages.error(request, "Too many changes in a minute. Wait and try again.")
        return True
    return False


def _dm(x, time=False, year=False):
    """'Tue 8 Dec', optionally with the year and the 24-hour time. No platform-only strftime codes: the day has no leading zero on every OS."""
    return f"{x:%a} {x.day} {x:%b}" + (f" {x.year}" if year else "") + (f" {x:%H:%M}" if time else "")


def _days_text(s, f, with_year=False):
    """All-day wording. f is the stored (exclusive) end, so the last shown day is the day before it."""
    last = (f - dt.timedelta(days=1)).date()
    if last == s.date():
        return f"{_dm(s, year=with_year)}, all day"
    return f"{_dm(s, year=with_year)} to {_dm(last, year=with_year)}, all day"


def _span(s, f, tz, all_day=False):
    """'Tue 02 Mar 10:00 to 11:00 Asia/Kolkata', or with the end date when it ends on another local day."""
    if all_day:
        return f"{_days_text(s, f)} {tz}"
    end = f"{f:%H:%M}" if s.date() == f.date() else f"{f:%a %d %b %H:%M}"
    return f"{s:%a %d %b %H:%M} to {end} {tz}"


def _warn_overlaps(request, ev):
    """After a save: say, without blocking or changing anything, which of the person's own events overlap.
    A failure here is logged and ignored: the save already happened and must still redirect normally."""
    try:
        shown, total, anchor = es.overlaps_for(request.user, ev)
        if not total:
            return
        bits = []
        for g in shown:
            o = g.first
            z = ZoneInfo(o.tz)
            part = _span(o.start_utc.astimezone(z), o.end_utc.astimezone(z), o.tz, o.event.all_day)
            if g.count > 1:
                part += f", {g.count} occurrences overlap"
            bits.append(f"{o.title} ({part})")
        more = f" and {total - len(shown)} more" if total > len(shown) else ""
        noun = "event" if total == 1 else "events"
        series = ""
        if ev.freq:
            z = ZoneInfo(ev.tz)
            series = f" For a repeating event only the 62 days from {anchor.astimezone(z):%a %d %b %Y} were checked."
        messages.warning(request, f"Heads up: this overlaps {total} other {noun} on your calendar: " + "; ".join(bits) + more + ". It was saved as entered." + series)
    except Exception:  # noqa: BLE001 - advisory only; never turn a saved event into an error page
        logging.getLogger(__name__).exception("overlap warning failed")


def _local(ev, tz_name):
    tz = ZoneInfo(tz_name)
    return ev.start_utc.astimezone(tz), ev.end_utc.astimezone(tz)


@login_required
def home(request):
    now = timezone.now()
    evs = list(
        es.events_for(
            request.user, now - dt.timedelta(hours=12), now + dt.timedelta(days=AGENDA_DAYS)
        )
    )
    mine_by_event = {
        g.event_id: g
        for g in Guest.objects.filter(person=request.user, event_id__in={e.pk for e in evs})
    }
    rows = []
    for e in evs:
        s, f = e.start_utc.astimezone(ZoneInfo(e.tz)), e.end_utc.astimezone(ZoneInfo(e.tz))
        mine = mine_by_event.get(e.pk)
        rows.append(
            {"e": e, "start": s, "end": f, "response": mine.response if mine else None,
             "response_label": mine.response_label if mine else None,
             "repeats": bool(e.freq), "when": _days_text(s, f, True) if e.all_day else ""}
        )  # fmt: skip
    return render(
        request, "events/home.html", {"rows": rows, "tz": DEFAULT_TZ, "days": AGENDA_DAYS}
    )


@login_required
def export_ics(request):
    """Download the person's own upcoming events as an .ics file. A plain GET of their own data; no sharing."""
    from django.http import HttpResponse

    from apps.events import ics

    try:
        text, _n = ics.export_events(request.user, timezone.now())
    except ValidationError as exc:
        return HttpResponse(" ".join(exc.messages), status=400, content_type="text/plain; charset=utf-8")
    resp = HttpResponse(text, content_type="text/calendar; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="salow-calendar.ics"'
    resp["Cache-Control"] = "private, no-store"
    return resp


MONTH_CAP = 3  # events named per day cell, the rest are counted


def _month_arg(raw):
    """YYYY-MM or None (this month). Anything else is a 400, not a silent fallback."""
    if raw in (None, ""):
        return None
    try:
        d = dt.datetime.strptime(raw, "%Y-%m")
    except ValueError:
        raise ValidationError("Month must look like 2026-12.") from None
    if not 2000 <= d.year <= 2100:
        raise ValidationError("Month must be between 2000 and 2100.")
    return d.date()


def _date_arg(raw):
    """YYYY-MM-DD or None (today). Anything else is a 400, not a silent fallback."""
    if raw in (None, ""):
        return None
    try:
        d = dt.datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError("Date must look like 2026-12-15.") from None
    if not 2000 <= d.year <= 2100:
        raise ValidationError("Date must be between 2000 and 2100.")
    return d


def _by_day(user, first, ndays):
    """{local date: [{e, start, end, time, ...}]} for ndays from first, own calendar, full list."""
    tz = ZoneInfo(DEFAULT_TZ)
    lo = dt.datetime.combine(first, dt.time.min, tzinfo=tz)
    hi = dt.datetime.combine(first + dt.timedelta(days=ndays), dt.time.min, tzinfo=tz)
    cells = {first + dt.timedelta(days=i): [] for i in range(ndays)}
    for e in es.events_for(user, lo, hi):
        z = ZoneInfo(e.tz) if e.all_day else tz  # an all-day event keeps the days its organiser chose, in its own zone
        s, f = e.start_utc.astimezone(z), e.end_utc.astimezone(z)
        d, last = s.date(), max(s, f - dt.timedelta(microseconds=1)).date()  # a zero-length row (the service refuses it) stays on its own day
        while d <= last:
            if d in cells:
                first_day = d == s.date()
                if e.all_day:
                    cells[d].append({"e": e, "time": "All day", "when": _days_text(s, f), "label": f"{e.title}, {_days_text(s, f)}"})
                    d += dt.timedelta(days=1)
                    continue
                cells[d].append(
                    {
                        "e": e,
                        "time": s.strftime("%H:%M") if first_day else "cont.",
                        "when": f"{_dm(s, True)} to {_dm(f, True)}",
                        "label": (
                            f"{e.title}, continues from an earlier day, until {_dm(f, True)}"
                            if not first_day
                            else f"{e.title}, {_dm(s, True)} to {_dm(f, True)}"
                        ),
                    }
                )
            d += dt.timedelta(days=1)
    return cells


def _range_view(request, ndays, template):
    tz = ZoneInfo(DEFAULT_TZ)
    try:
        d = _date_arg(request.GET.get("d"))
    except ValidationError as exc:
        return render(request, template, {"error": " ".join(exc.messages)}, status=400)
    if d is None:
        d = timezone.now().astimezone(tz).date()
    if ndays == 7:
        d = d - dt.timedelta(days=d.weekday())
    cells = _by_day(request.user, d, ndays)
    today = timezone.now().astimezone(tz).date()
    days = [{"date": k, "items": v, "today": k == today} for k, v in cells.items()]
    return render(
        request,
        template,
        {
            "days": days,
            "start": d,
            "end": d + dt.timedelta(days=ndays - 1),
            "prev": (d - dt.timedelta(days=ndays)).isoformat(),
            "next": (d + dt.timedelta(days=ndays)).isoformat(),
            "month": d.strftime("%Y-%m"),
            "tz": DEFAULT_TZ,
        },
    )


@login_required
def week_view(request):
    """Monday to Sunday, every event of every day listed in full (no cap)."""
    return _range_view(request, 7, "events/week.html")


@login_required
def day_view(request):
    """One day, every event listed in full with its full time range."""
    return _range_view(request, 1, "events/day.html")


@login_required
def month_view(request):
    """Month grid of the person's own calendar (same events as the agenda), Monday first, days
    in the site zone. An event is placed on every local day it touches."""
    tz = ZoneInfo(DEFAULT_TZ)
    try:
        first = _month_arg(request.GET.get("m"))
    except ValidationError as exc:
        return render(request, "events/month.html", {"error": " ".join(exc.messages)}, status=400)
    if first is None:
        first = timezone.now().astimezone(tz).date().replace(day=1)
    grid_start = first - dt.timedelta(days=first.weekday())
    nxt = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    weeks = ((nxt - grid_start).days + 6) // 7
    cells = _by_day(request.user, grid_start, 7 * weeks)
    today = timezone.now().astimezone(tz).date()
    days = [
        {
            "date": d,
            "other": d.month != first.month,
            "today": d == today,
            "shown": v[:MONTH_CAP],
            "more": max(0, len(v) - MONTH_CAP),
        }
        for d, v in cells.items()
    ]
    prev = (first - dt.timedelta(days=1)).replace(day=1)
    return render(
        request,
        "events/month.html",
        {
            "weeks": [days[i : i + 7] for i in range(0, len(days), 7)],
            "first": first,
            "prev": prev.strftime("%Y-%m"),
            "next": nxt.strftime("%Y-%m"),
            "tz": DEFAULT_TZ,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def new_event(request):
    ctx = {"tz": DEFAULT_TZ, "form": {"tz": DEFAULT_TZ}, "action": "Create event",
           "freqs": FREQ_CHOICES, "weekdays": WEEKDAY_CHOICES, "form_weekdays": ""}  # fmt: skip
    if request.method == "POST":
        ctx["form"] = _typed(request.POST, request.POST.get("all_day") == "on")
        ctx["form_weekdays"] = request.POST.getlist("weekday")
        all_day = request.POST.get("all_day") == "on"
        ctx["date_only"] = all_day
        if _limited(request):
            return render(request, "events/form.html", ctx, status=429)
        try:
            ev = es.create_event(
                request.user,
                request.POST.get("title"),
                _dt(request.POST.get("start"), all_day),
                _dt(request.POST.get("end"), all_day),
                request.POST.get("tz", DEFAULT_TZ),
                _ids_to_pks(request.POST.get("guests")),
                rule=_rule_from(request.POST),
                location=request.POST.get("location", ""),
                description=request.POST.get("description", ""),
                all_day=all_day,
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return render(request, "events/form.html", ctx, status=400)
        except PermissionDenied:
            return render(request, "events/form.html", ctx, status=403)
        messages.success(
            request,
            "Event created. Any invited guests can see it on their Calendar. Nobody is emailed or pushed.",
        )
        _warn_overlaps(request, ev)
        return redirect("events:detail", event_id=ev.public_id)
    return render(request, "events/form.html", ctx)


@login_required
def detail(request, event_id):
    ev = es.get_event(request.user, event_id)
    s, f = _local(ev, ev.tz)
    guests = list(ev.guests.select_related("person").order_by("person__employee_id"))
    mine = next((g for g in guests if g.person_id == request.user.pk), None)
    upcoming, skipped = [], []
    nav = {}
    if ev.freq:
        tz = ZoneInfo(ev.tz)
        gone = set(ev.exceptions.values_list("local_date", flat=True))
        today = timezone.now().astimezone(tz).date()
        start_d, note = today, ""
        raw = request.GET.get("from", "")
        if raw:
            try:
                start_d = dt.datetime.strptime(raw, "%Y-%m-%d").date()
            except ValueError:
                note = "That date was not understood, so the list starts today."
        more = False
        prior = []  # shown (not cancelled) occurrence dates before the list start
        for d in rec.local_dates(ev):
            o = rec.occurrence(ev, d)
            if o is None:
                continue
            row = {"date": d, "start": o[0].astimezone(tz), "end": o[1].astimezone(tz)}
            if d in gone:
                skipped.append(row)
            if d < start_d:
                if d not in gone:
                    prior.append(d)
                continue
            if d in gone:
                continue
            if len(upcoming) < PAGE_OCC:
                upcoming.append(row)
            else:
                more = True
                break
        nav = {
            "from": start_d.isoformat(),
            "note": note,
            "next": (upcoming[-1]["date"] + dt.timedelta(days=1)).isoformat() if more else "",
            "has_earlier": bool(prior),
            # the previous page: the PAGE_OCC shown occurrences before this one, like Later forward
            "earlier": (prior[-PAGE_OCC:][0] if prior else start_d).isoformat(),
        }
    return render(
        request,
        "events/detail.html",
        {
            "rule_text": rec.describe(ev),
            "all_day_text": _days_text(s, f, True) if ev.all_day else "",
            "occ_nav": nav,
            "upcoming": upcoming,
            "skipped": skipped,
            "e": ev,
            "start": s,
            "end": f,
            "guests": guests,
            "mine": mine,
            "is_organizer": ev.organizer_id == request.user.pk,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def edit(request, event_id):
    ev = es.get_event(request.user, event_id)
    if ev.organizer_id != request.user.pk:
        from django.http import Http404

        raise Http404
    s, f = _local(ev, ev.tz)
    form = {
        "title": ev.title,
        "start": s.strftime("%Y-%m-%d" if ev.all_day else "%Y-%m-%dT%H:%M"),
        "end": (f - dt.timedelta(days=1)).strftime("%Y-%m-%d") if ev.all_day else f.strftime("%Y-%m-%dT%H:%M"),
        "tz": ev.tz,
        "location": ev.location,
        "description": ev.description,
        "version": ev.version,
    }
    ctx = {"e": ev, "form": form, "action": "Save changes", "editing": True, "tz": ev.tz, "date_only": ev.all_day}
    if request.method == "POST":
        ctx["form"] = _typed(request.POST, ev.all_day)
        if _limited(request):
            return render(request, "events/form.html", ctx, status=429)
        try:
            es.update_event(
                request.user,
                event_id,
                request.POST.get("version", ""),
                request.POST.get("title"),
                _dt(request.POST.get("start"), ev.all_day),
                _dt(request.POST.get("end"), ev.all_day),
                request.POST.get("tz", ev.tz),
                location=request.POST.get("location"),
                description=request.POST.get("description"),
            )
        except es.StaleEvent:
            fresh = es.get_event(request.user, event_id)
            ctx["conflict"] = fresh
            return render(request, "events/form.html", ctx, status=409)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return render(request, "events/form.html", ctx, status=400)
        messages.success(
            request, "Event saved. Guests keep their earlier answers and are not notified."
        )
        _warn_overlaps(request, es.get_event(request.user, event_id))
        return redirect("events:detail", event_id=event_id)
    return render(request, "events/form.html", ctx)


@login_required
@require_POST
def respond_view(request, event_id):
    if _limited(request):
        return redirect("events:detail", event_id=event_id)
    try:
        es.respond(request.user, event_id, request.POST.get("response", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("events:detail", event_id=event_id)


def _back(request, event_id):
    """Back to the series page, on the same page of occurrences (a valid from date only)."""
    from django.urls import reverse

    try:
        d = dt.datetime.strptime(request.POST.get("from", ""), "%Y-%m-%d").date()
        return redirect(reverse("events:detail", args=[event_id]) + f"?from={d.isoformat()}")
    except ValueError:
        return redirect("events:detail", event_id=event_id)


@login_required
@require_POST
def add_guests_view(request, event_id):
    ev = es.get_event(request.user, event_id)
    if ev.organizer_id != request.user.pk:
        from django.http import Http404

        raise Http404
    if _limited(request):
        return redirect("events:detail", event_id=event_id)
    try:
        n, noticed = es.add_guests(request.user, event_id, _ids_to_pks(request.POST.get("guests")))
        word = f"{n} guest{'s' if n != 1 else ''} added."
        if noticed == n:
            messages.success(request, f"{word} An in-app notice was written for each. Nobody is emailed or pushed.")
        else:
            messages.warning(request, f"{word} An in-app notice was written for {noticed} of them; the rest could not be notified. Nobody is emailed or pushed.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("events:detail", event_id=event_id)


@login_required
@require_POST
def remove_guest_view(request, event_id):
    ev = es.get_event(request.user, event_id)
    if ev.organizer_id != request.user.pk:
        from django.http import Http404

        raise Http404
    if _limited(request):
        return redirect("events:detail", event_id=event_id)
    raw = request.POST.get("person", "")
    if not raw.isdigit() or len(raw) > 18:
        from django.http import Http404

        raise Http404
    try:
        es.remove_guest(request.user, event_id, int(raw))
        messages.success(request, "Guest removed. The event is gone from their calendar. They are not notified.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("events:detail", event_id=event_id)


@login_required
@require_POST
def skip_view(request, event_id):
    """Organiser cancels one occurrence of a repeating event (by its local date)."""
    ev = es.get_event(request.user, event_id)
    if ev.organizer_id != request.user.pk:
        from django.http import Http404

        raise Http404
    if _limited(request):
        return _back(request, event_id)
    try:
        d = dt.datetime.strptime(request.POST.get("date", ""), "%Y-%m-%d").date()
        es.skip_occurrence(request.user, event_id, d)
        messages.success(request, f"{_dm(d, year=True)} cancelled. The other occurrences are unchanged.")
    except ValueError:
        messages.error(request, "Choose an occurrence to cancel.")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return _back(request, event_id)


@login_required
@require_http_methods(["GET", "POST"])
def cancel_view(request, event_id):
    ev = es.get_event(request.user, event_id)
    if ev.organizer_id != request.user.pk:
        from django.http import Http404

        raise Http404
    if request.method == "POST" and request.POST.get("confirm") == "yes":
        if not _limited(request):
            es.cancel_event(request.user, event_id)
            messages.success(
                request, "Event cancelled. It stays visible to guests, marked cancelled."
            )
        return redirect("events:detail", event_id=event_id)
    return render(request, "events/cancel.html", {"e": ev})


@login_required
def busy_view(request):
    raw_day = request.GET.get("date", "")
    ctx = {
        "tz": DEFAULT_TZ,
        "date": raw_day,
        "people": request.GET.get("people", ""),
        "result": None,
    }
    if raw_day and request.GET.get("people"):
        try:
            day = dt.datetime.strptime(raw_day, "%Y-%m-%d")
            tz = ZoneInfo(DEFAULT_TZ)
            start = day.replace(tzinfo=tz)
            end = (day + dt.timedelta(days=1)).replace(tzinfo=tz)
            pks = _ids_to_pks(request.GET.get("people"))
            busy = es.free_busy(request.user, pks, start, end)
            names = {u.pk: u for u in get_user_model().objects.filter(pk__in=pks)}
            ctx["result"] = [
                (
                    names[pk].employee_id,
                    [(s.astimezone(tz), e.astimezone(tz)) for s, e in busy.get(pk, [])],
                )
                for pk in pks
            ]
        except (ValueError, ValidationError) as exc:
            messages.error(
                request, " ".join(getattr(exc, "messages", ["Enter a date as YYYY-MM-DD."]))
            )
    return render(request, "events/busy.html", ctx)
