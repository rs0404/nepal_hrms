"""Payroll Entry dates and Payroll Month (BS), from Nepal HRMS Settings.

The period basis (Nepali Month, or a Custom Day Range such as 29th-28th) lives
in Nepal HRMS Settings; nepal_compliance's "Payroll Month (BS)" field always
meant the whole Nepali month. These helpers give the Payroll Entry form one
answer for all three fields:

- a new entry starts with the period after the company's last Payroll Entry,
  or the period containing today when there is none;
- picking a month gives that month's period under the configured basis;
- dates typed by hand get the month they match, or none.

A period is named by the BS month it ends in (see period.resolve_bs_period),
which is also how Payroll Entries are named: 29 Kartik - 28 Mangsir is Mangsir.
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, nowdate

MONTH_FIELD = "nepali_payroll_month"


def month_labels():
	"""The twelve Payroll Month (BS) options, Baishakh first; [] without the field."""
	field = frappe.get_meta("Payroll Entry").get_field(MONTH_FIELD)
	if not field or not field.options:
		return []
	labels = [option for option in field.options.split("\n") if option.strip()]
	return labels if len(labels) == 12 else []


def _describe(start, end):
	"""The period dict for a (start, end) window, named by the month it ends in."""
	from nepal_hrms.custom_code.payroll.period import bs_month_of

	bs_year, bs_month = bs_month_of(end)
	labels = month_labels()
	return {
		"start_date": str(start),
		"end_date": str(end),
		"bs_year": bs_year,
		"bs_month": bs_month,
		"month_label": labels[bs_month - 1] if labels and bs_month else "",
	}


def last_payroll_entry(company, payroll_frequency="Monthly"):
	"""The latest Payroll Entry that is not cancelled, for this company and frequency."""
	filters = {"docstatus": ["<", 2], "payroll_frequency": payroll_frequency or "Monthly"}
	if company:
		filters["company"] = company
	rows = frappe.get_all(
		"Payroll Entry",
		filters=filters,
		fields=["name", "start_date", "end_date"],
		order_by="end_date desc",
		limit=1,
	)
	return rows[0] if rows else None


def next_period(company=None, today=None):
	from nepal_hrms.custom_code.payroll.period import period_containing

	last = last_payroll_entry(company)
	reference = add_days(getdate(last.end_date), 1) if last and last.end_date else getdate(today or nowdate())
	start, end, _days = period_containing(reference)
	if not start:
		return {}
	period = _describe(start, end)
	period["after_entry"] = last.name if last else None
	return period


def period_for_month(month_label, reference_date=None):
	"""The period a picked month names: the occurrence nearest the reference date."""
	from nepal_hrms.custom_code.payroll.period import bs_month_of, resolve_bs_period

	labels = month_labels()
	if month_label not in labels:
		return {}
	bs_month = labels.index(month_label) + 1
	reference = getdate(reference_date or nowdate())
	ref_year, _ref_month = bs_month_of(reference)
	if not ref_year:
		return {}

	best = None
	for bs_year in (ref_year - 1, ref_year, ref_year + 1):
		start, end, _days = resolve_bs_period(bs_year, bs_month)
		if not start:
			continue
		distance = abs((getdate(start) - reference).days)
		if best is None or distance < best[0]:
			best = (distance, start, end)
	return _describe(best[1], best[2]) if best else {}


def month_for_dates(start_date, end_date):
	"""The month label when the dates are exactly one period, else ""."""
	from nepal_hrms.custom_code.payroll.period import period_containing

	if not (start_date and end_date):
		return ""
	start, end, _days = period_containing(start_date)
	if not start or getdate(start) != getdate(start_date) or getdate(end) != getdate(end_date):
		return ""
	return _describe(start, end)["month_label"]


def _check_access():
	if not frappe.has_permission("Payroll Entry", "read"):
		frappe.throw(_("Not permitted to read Payroll Entries."), frappe.PermissionError)


@frappe.whitelist()
def get_next_payroll_entry_period(company: str | None = None) -> dict:
	"""Dates and Payroll Month (BS) for a new Payroll Entry."""
	_check_access()
	return next_period(company)


@frappe.whitelist()
def get_payroll_period_for_month(month_label: str, reference_date: str | None = None) -> dict:
	"""Dates for the month picked in Payroll Month (BS)."""
	_check_access()
	return period_for_month(month_label, reference_date)


@frappe.whitelist()
def get_payroll_month_for_dates(start_date: str, end_date: str) -> str:
	"""The Payroll Month (BS) that hand-typed dates match, or ""."""
	_check_access()
	return month_for_dates(start_date, end_date)

