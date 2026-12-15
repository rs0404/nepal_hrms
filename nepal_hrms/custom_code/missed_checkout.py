# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Missed check-out: a second IN near the shift end is the forgotten OUT.

Staff punch IN in the morning and, leaving, punch again without switching the
app or device to OUT. Under "Strictly based on Log Type" that day has no OUT, so
it scores 0 hours and is marked Absent. Before auto attendance marks such a
shift, the second IN is rewritten as OUT on the check-in itself, so the stored
punches, the attendance and every later recalculation agree.
"""

from datetime import timedelta
from itertools import groupby

import frappe
from frappe import _
from frappe.utils import cint, format_datetime, get_datetime, get_url

from nepal_hrms.custom_code.attendance_policy import get_hr_settings

STRICT_LOG_TYPE = "Strictly based on Log Type in Employee Checkin"
DEFAULT_WINDOW_MINS = 60


def _enabled(settings):
	# Settings rows saved before the field existed read as unset: the feature is
	# on by default, so only an explicit 0 turns it off.
	value = settings.get("auto_correct_missed_checkout")
	return True if value in (None, "") else bool(cint(value))


def _window(settings):
	value = settings.get("missed_checkout_window_mins")
	return DEFAULT_WINDOW_MINS if value in (None, "") else max(cint(value), 0)


def _notify_enabled(settings):
	value = settings.get("notify_missed_checkout_on_raven")
	return True if value in (None, "") else bool(cint(value))


def _shift_punches(employee, shift_start):
	"""Every punch of this employee's shift occurrence, linked or not."""
	return frappe.get_all(
		"Employee Checkin",
		filters={"employee": employee, "shift_start": shift_start, "offshift": 0},
		fields=["name", "log_type", "time", "custom_attendance_type"],
		order_by="time asc",
	)


def missed_checkout(punches, shift_end, window_mins):
	"""The punch to treat as OUT, or None.

	Only the plain case: exactly two Normal punches, both IN, the first before the
	window opens and the second inside it (from shift_end - window_mins onward).
	"""
	if len(punches) != 2 or not shift_end:
		return None
	first, second = punches
	for punch in punches:
		if (punch.get("log_type") or "").upper() != "IN":
			return None
		if (punch.get("custom_attendance_type") or "Normal").strip() != "Normal":
			return None
	window_start = get_datetime(shift_end) - timedelta(minutes=window_mins)
	if get_datetime(first.time) >= window_start or get_datetime(second.time) < window_start:
		return None
	return second


def correct_missed_checkouts(shift_type, logs):
	"""Rewrite each shift's late second IN as OUT, in the DB and in `logs`.

	`logs` are the dicts ShiftType._process is about to mark; they are changed in
	place so this run's attendance already sees the OUT. Returns the punch names
	that were changed.
	"""
	if not logs or shift_type.determine_check_in_and_check_out != STRICT_LOG_TYPE:
		return []
	settings = get_hr_settings()
	if not _enabled(settings):
		return []
	window_mins = _window(settings)

	by_name = {log.get("name"): log for log in logs}
	group_key = lambda log: (log["employee"], log["shift_start"])  # noqa: E731
	changed = []
	for (employee, shift_start), group in groupby(sorted(logs, key=group_key), key=group_key):
		group = list(group)
		punches = _shift_punches(employee, shift_start)
		punch = missed_checkout(punches, group[0].get("shift_end"), window_mins)
		if not punch:
			continue
		first = punches[0]
		_set_out(punch, first, shift_type.name)
		if punch.name in by_name:
			by_name[punch.name]["log_type"] = "OUT"
		changed.append(punch.name)
		if _notify_enabled(settings):
			_notify_employee(employee, punch, group[0].get("shift_end"), settings)
	return changed


def _set_out(punch, first, shift_name):
	frappe.db.set_value("Employee Checkin", punch.name, "log_type", "OUT")
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Comment",
			"reference_doctype": "Employee Checkin",
			"reference_name": punch.name,
			"content": _(
				"Punched as IN, changed to OUT: it was the second IN of shift {0} "
				"(first IN at {1}) and came near the shift end, so it was taken as "
				"a forgotten check-out."
			).format(shift_name, format_datetime(first.time, "HH:mm")),
		}
	).insert(ignore_permissions=True)


def _bot_name(settings):
	if settings.get("raven_bot_source") == "Existing Bot":
		return (settings.get("raven_bot") or "").strip()
	return (settings.get("new_raven_bot_name") or "Nepal HRMS").strip()


def _request_fix_url(settings):
	route = (settings.get("pwa_route") or "hr").strip("/")
	return get_url(f"/{route}/attendance-requests/new")


def _bs_day(when):
	"""Fri, 11 Mangsir -- the punch's day in Nepali (BS) date."""
	from nepal_hrms.api.payroll_exports import BS_MONTHS
	from nepal_hrms.api.salary_tax_sheet import _bs

	bs = _bs(when)
	return "{0}, {1} {2}".format(
		format_datetime(when, "EEE"), int(bs["day"]), BS_MONTHS[int(bs["month"]) - 1]
	)


def missed_checkout_message(punch, shift_end, settings):
	"""Raven DM, built to be read at a glance: what changed, then what to do."""
	return (
		"<h4>{heading}</h4>"
		"<p><strong>{time}</strong> &nbsp;<s>IN</s> → <strong>OUT</strong></p>"
		"<p><em>{day} · {shift_ends} {end}</em></p>"
		"<p>{next_time}</p>"
		'<p><a href="{url}">{fix}</a></p>'
	).format(
		heading=_("Check-out fixed"),
		time=format_datetime(punch.time, "HH:mm"),
		day=_bs_day(punch.time),
		shift_ends=_("shift ends"),
		end=format_datetime(shift_end, "HH:mm"),
		next_time=_("Next time, tap <strong>OUT</strong> when you leave."),
		url=_request_fix_url(settings),
		fix=_("Not right? Request a fix"),
	)


def _notify_employee(employee, punch, shift_end, settings):
	"""DM the employee from the Nepal HRMS bot. Never blocks attendance."""
	try:
		from nepal_hrms.notifications.raven_guard import raven_available

		if not raven_available():
			return
		user = frappe.db.get_value("Employee", employee, "user_id")
		bot_name = _bot_name(settings)
		if not user or not bot_name or not frappe.db.exists("Raven Bot", bot_name):
			return
		if not frappe.db.exists("Raven User", {"user": user}):
			return
		frappe.get_doc("Raven Bot", bot_name).send_direct_message(
			user_id=user, text=missed_checkout_message(punch, shift_end, settings)
		)
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Missed check-out Raven message failed")
