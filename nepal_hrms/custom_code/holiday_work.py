# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Work on holidays and weekly offs, and the compensatory-leave hours pool.

A day the employee punched in on a holiday is holiday work: status Present (Frappe
HR's comp-off check reads that), custom_holiday_work ticked and the hours kept in
custom_holiday_work_hours. The shift's working-hours threshold is for working
days; a short visit on a Sunday is not an absence.

With the pool on (Nepal HRMS Settings), those hours add up across holidays, and a
Compensatory Leave Request claims days from the total: hours_per_day buys one
day, half of it half a day. Holidays under the minimum add nothing. Hours lapse by
the expiry rule; claims draw on the hours that lapse first.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, flt, format_date, getdate, today

from nepal_hrms.custom_code.attendance_holiday import (
	covering_leave_application,
	has_checkins,
	holiday_info,
	is_sandwiched,
)

SETTINGS = "Nepal HRMS Settings"
EXPIRY_RULES = ("Leave Year", "Same Month", "3 Months", "6 Months", "90 Days", "Never")
REST_STATUSES = ("Absent", "Half Day", "Holiday", "Weekly Off", "")


def _setting(field, default):
	if not frappe.get_meta(SETTINGS).has_field(field):
		return default
	value = frappe.db.get_single_value(SETTINGS, field)
	return default if value in (None, "") else value


def pool_settings():
	"""Pool settings, with an unset value read as its default (on, 2 h, 8 h, Leave Year)."""
	stored = frappe.db.sql(
		"select value from tabSingles where doctype=%s and field='enable_holiday_hours_pool'",
		(SETTINGS,),
	)
	enabled = True if not stored or stored[0][0] in (None, "") else bool(cint(stored[0][0]))
	expiry = _setting("holiday_pool_expiry", "Leave Year")
	return frappe._dict(
		enabled=enabled,
		min_hours=flt(_setting("holiday_pool_min_hours", 2)),
		hours_per_day=flt(_setting("holiday_pool_hours_per_day", 8)) or 8.0,
		expiry=expiry if expiry in EXPIRY_RULES else "Leave Year",
	)


# ---------------------------------------------------------------------------
# Marking the attendance
# ---------------------------------------------------------------------------


def day_hours(doc):
	"""Hours worked that day, approved out-of-office time included."""
	return round(flt(getattr(doc, "working_hours", 0)) + flt(getattr(doc, "custom_ooo_hours", 0)), 2)


def _fields_ready():
	return frappe.get_meta("Attendance").has_field("custom_holiday_work")


def apply_holiday_work(doc):
	"""Mark (or unmark) an Attendance as holiday work, in memory.

	On a holiday the employee punched in on -- no approved leave covering it and
	not sandwiched between absences -- the status becomes Present whatever the
	shift threshold said. Returns True when the day is holiday work.
	"""
	if not _fields_ready():
		return False

	worked = False
	if doc.employee and doc.attendance_date:
		info = holiday_info(doc.employee, doc.attendance_date)
		worked = bool(
			info.is_holiday
			and (doc.status or "") != "On Leave"
			and has_checkins(doc.employee, doc.attendance_date, getattr(doc, "name", None))
			and not covering_leave_application(doc.employee, doc.attendance_date)
			and not is_sandwiched(doc.employee, doc.attendance_date)
		)

	if worked:
		if (doc.status or "") in REST_STATUSES:
			doc.status = "Present"
			doc.leave_type = None
			if hasattr(doc, "half_day_status"):
				doc.half_day_status = None
		doc.custom_holiday_work = 1
		doc.custom_holiday_work_hours = day_hours(doc)
	else:
		doc.custom_holiday_work = 0
		doc.custom_holiday_work_hours = 0
	return worked


def validate_attendance_holiday_work(doc, method=None):
	"""Attendance validate hook, after the late/early policy has run."""
	apply_holiday_work(doc)


# ---------------------------------------------------------------------------
# The pool
# ---------------------------------------------------------------------------


def expiry_date(employee, day, rule, company=None):
	"""Last date the hours earned on `day` can be claimed; None means never."""
	day = getdate(day)
	if rule == "Never":
		return None
	if rule == "90 Days":
		return add_days(day, 90)
	if rule == "3 Months":
		return add_months(day, 3)
	if rule == "6 Months":
		return add_months(day, 6)
	if rule == "Same Month":
		from nepal_hrms.api.attendance_calendar import _default_payroll_window

		return _default_payroll_window(ref_date=day)[1]
	# Leave Year
	from hrms.hr.utils import get_leave_period

	company = company or frappe.db.get_value("Employee", employee, "company")
	period = get_leave_period(day, day, company)
	if period:
		return getdate(period[0].to_date)
	return add_days(add_months(day, 12), -1)


def _date_based_claim_days(employee):
	"""Holidays already paid for by an old one-date-per-request claim."""
	days = set()
	for row in frappe.get_all(
		"Compensatory Leave Request",
		filters={"employee": employee, "docstatus": ["<", 2], "custom_pool_claim": 0},
		fields=["work_from_date", "work_end_date", "status"],
	):
		if row.status == "Rejected" or not row.work_from_date:
			continue
		d = getdate(row.work_from_date)
		end = getdate(row.work_end_date or row.work_from_date)
		while d <= end:
			days.add(d)
			d = add_days(d, 1)
	return days


def pool_ledger(employee, on_date=None, exclude=None, settings=None):
	"""Earned holiday hours with what is left of each, as of `on_date`.

	Claims (submitted, and open ones, which reserve their hours) are taken in the
	order they were made, each from the hours that lapse soonest among those still
	valid on the day it was made.
	"""
	settings = settings or pool_settings()
	on_date = getdate(on_date or today())
	company = frappe.db.get_value("Employee", employee, "company")
	paid_days = _date_based_claim_days(employee)

	entries = []
	for row in frappe.get_all(
		"Attendance",
		filters={
			"employee": employee,
			"docstatus": 1,
			"custom_holiday_work": 1,
			"custom_holiday_work_hours": [">=", settings.min_hours],
			"attendance_date": ["<=", on_date],
		},
		fields=["name", "attendance_date", "custom_holiday_work_hours"],
		order_by="attendance_date asc",
	):
		day = getdate(row.attendance_date)
		if day in paid_days:
			continue
		entries.append(
			frappe._dict(
				attendance=row.name,
				date=day,
				hours=flt(row.custom_holiday_work_hours),
				left=flt(row.custom_holiday_work_hours),
				expires=expiry_date(employee, day, settings.expiry, company),
			)
		)

	claim_filters = {
		"employee": employee,
		"docstatus": ["<", 2],
		"custom_pool_claim": 1,
		"status": ["!=", "Rejected"],
	}
	if exclude:
		claim_filters["name"] = ["!=", exclude]
	for claim in frappe.get_all(
		"Compensatory Leave Request",
		filters=claim_filters,
		fields=["name", "creation", "custom_pool_hours"],
		order_by="creation asc",
	):
		_consume(entries, flt(claim.custom_pool_hours), getdate(claim.creation))

	for e in entries:
		e.valid = e.left > 0 and (e.expires is None or e.expires >= on_date)
	return entries


def _usable(entries, on_date):
	return sorted(
		(e for e in entries if e.left > 0 and e.date <= on_date and (e.expires is None or e.expires >= on_date)),
		key=lambda e: (e.expires or getdate("9999-12-31"), e.date),
	)


def _consume(entries, hours, on_date):
	"""Take `hours` from entries valid on `on_date`, soonest-to-lapse first."""
	used = []
	for e in _usable(entries, on_date):
		if hours <= 0:
			break
		take = min(e.left, hours)
		e.left = round(e.left - take, 2)
		hours = round(hours - take, 2)
		used.append((e, take))
	return used


def pool_balance(employee, on_date=None, exclude=None):
	"""Hours and days (in half-day steps) the employee can claim today."""
	settings = pool_settings()
	on_date = getdate(on_date or today())
	entries = pool_ledger(employee, on_date, exclude, settings)
	hours = round(sum(e.left for e in entries if e.valid), 2)
	half = settings.hours_per_day / 2
	days = (int(hours // half) * 0.5) if half else 0
	return frappe._dict(
		enabled=settings.enabled,
		hours=hours,
		days=days,
		hours_per_day=settings.hours_per_day,
		min_hours=settings.min_hours,
		expiry=settings.expiry,
		entries=[
			{
				"attendance": e.attendance,
				"date": str(e.date),
				"hours": e.hours,
				"left": e.left,
				"expires": str(e.expires) if e.expires else None,
			}
			for e in entries
			if e.valid
		],
	)


@frappe.whitelist()
def get_holiday_pool(employee: str | None = None):
	"""The PWA's and the form's view of the pool, for the signed-in employee by default."""
	return pool_balance(_employee_for_request(employee))


def _employee_for_request(employee=None):
	if not employee:
		employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
	if not employee:
		frappe.throw(_("No Employee is linked to your user."))
	if not frappe.has_permission("Employee", "read", employee):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return employee


# ---------------------------------------------------------------------------
# A pool claim on a Compensatory Leave Request
# ---------------------------------------------------------------------------


def plan_pool_claim(doc):
	"""Fill a pool claim's hours, work dates and drawn-on list; throw if short."""
	settings = pool_settings()
	days = flt(doc.custom_pool_days)
	if days <= 0:
		frappe.throw(_("Enter the number of days to claim (½, 1, 1½ ...)."))
	if round(days * 2) != days * 2:
		frappe.throw(_("Days to Claim must be in half-day steps: 0.5, 1, 1.5 ..."))

	claim_date = getdate(doc.creation) if doc.get("creation") else getdate(today())
	entries = pool_ledger(doc.employee, claim_date, exclude=doc.name if not doc.is_new() else None, settings=settings)
	need = round(days * settings.hours_per_day, 2)
	have = round(sum(e.left for e in _usable(entries, claim_date)), 2)
	if need > have + 0.001:
		frappe.throw(
			_("{0} day(s) need {1} h of holiday work; {2} h are in the pool.").format(
				frappe.bold(days), frappe.bold(need), frappe.bold(have)
			),
			title=_("Not Enough Holiday Hours"),
		)

	used = _consume(entries, need, claim_date)
	dates = sorted(e.date for e, _take in used)
	doc.custom_pool_claim = 1
	doc.custom_pool_hours = need
	doc.work_from_date = dates[0]
	doc.work_end_date = dates[-1]
	doc.half_day = 0
	doc.half_day_date = None
	doc.custom_pool_details = "\n".join(
		f"{format_date(e.date)}: {flt(take, 2)} h of {flt(e.hours, 2)} h ({e.attendance})"
		for e, take in sorted(used, key=lambda u: u[0].date)
	)
