# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint

from nepal_hrms.api.cnr_applications import CNR_DOCTYPES, _team_employee_names


REQUEST_FIELDS = {
	"Leave Application": [
		"name",
		"employee",
		"employee_name",
		"leave_type",
		"status",
		"from_date",
		"to_date",
		"half_day",
		"half_day_date",
		"description",
		"total_leave_days",
		"leave_balance",
		"leave_approver",
		"docstatus",
		"creation",
		"modified",
	],
	"Expense Claim": [
		"name",
		"employee",
		"employee_name",
		"approval_status",
		"status",
		"expense_approver",
		"total_claimed_amount",
		"posting_date",
		"company",
		"docstatus",
		"creation",
		"modified",
	],
	"Shift Request": [
		"name",
		"employee",
		"employee_name",
		"shift_type",
		"from_date",
		"to_date",
		"status",
		"approver",
		"docstatus",
		"creation",
		"modified",
	],
	"Compensatory Leave Request": [
		"name",
		"employee",
		"employee_name",
		"leave_type",
		"work_from_date",
		"work_end_date",
		"half_day",
		"half_day_date",
		"reason",
		"status",
		"leave_allocation",
		"docstatus",
		"creation",
		"modified",
	],
	"Attendance Request": [
		"name",
		"employee",
		"employee_name",
		"reason",
		"from_date",
		"to_date",
		"include_holidays",
		"shift",
		"status",
		"docstatus",
		"creation",
		"modified",
	],
}

CNR_FIELDS = [
	"name",
	"employee",
	"employee_name",
	"attendance_date",
	"type_of_work",
	"status",
	"reason",
	"docstatus",
	"creation",
	"modified",
	"attendance",
]


def _is_hr_user():
	return bool(
		set(frappe.get_roles())
		& {"HR Manager", "HR User", "System Manager"}
	)


def _approved_filters(doctype):
	filters = {"docstatus": ["<", 2]}
	if doctype == "Expense Claim":
		filters["approval_status"] = "Approved"
	elif doctype == "Compensatory Leave Request":
		# Submitting is what approves it (and grants the leave); a request
		# submitted from Desk may carry no status at all.
		filters["docstatus"] = 1
	else:
		filters["status"] = "Approved"

	if _is_hr_user():
		return filters

	approver_field = {
		"Leave Application": "leave_approver",
		"Expense Claim": "expense_approver",
		"Shift Request": "approver",
	}.get(doctype)
	if approver_field:
		filters[approver_field] = frappe.session.user
		return filters

	team = _team_employee_names()
	filters["employee"] = ["in", team or ["__none__"]]
	return filters


def _available_fields(doctype, fields):
	meta = frappe.get_meta(doctype)
	return [field for field in fields if field in {"name", "creation", "modified", "docstatus"} or meta.has_field(field)]


@frappe.whitelist()
def get_recently_approved_team_requests(limit=20):
	"""Return recently approved requests that the current user is allowed to review."""
	limit = max(1, min(cint(limit) or 20, 100))
	requests = []

	for doctype, fields in REQUEST_FIELDS.items():
		rows = frappe.get_list(
			doctype,
			filters=_approved_filters(doctype),
			fields=_available_fields(doctype, fields),
			order_by="modified desc",
			limit_page_length=limit,
		)
		for row in rows:
			row["doctype"] = doctype
			requests.append(row)

	for doctype in CNR_DOCTYPES:
		fields = list(CNR_FIELDS)
		meta = frappe.get_meta(doctype)
		for fieldname in (
			"estimated_late_entry_time",
			"estimated_from_time",
			"estimated_to_time",
		):
			if meta.has_field(fieldname):
				fields.append(fieldname)
		if meta.has_field("late_entry_time"):
			fields.append("late_entry_time")
		if meta.has_field("early_exit_time"):
			fields.append("early_exit_time")
		if meta.has_field("from_time"):
			fields.extend(["from_time", "to_time", "total_hours"])

		rows = frappe.get_list(
			doctype,
			filters=_approved_filters(doctype),
			fields=_available_fields(doctype, fields),
			order_by="modified desc",
			limit_page_length=limit,
		)
		for row in rows:
			row["doctype"] = doctype
			requests.append(row)

	requests.sort(
		key=lambda row: str(row.get("modified") or row.get("creation") or ""),
		reverse=True,
	)
	from nepal_hrms.api.request_comments import attach_comment_counts

	return attach_comment_counts(requests[:limit])


# What an employee may withdraw from the PWA: their own requests nobody has
# decided yet. Expense claims and shift requests are not on the list.
WITHDRAWABLE_DOCTYPES = (
	"Late Entry Application",
	"Early Exit Application",
	"Out of Office Application",
	"Attendance Request",
	"Leave Application",
	"Compensatory Leave Request",
)
UNDECIDED_STATUSES = ("", "Draft", "Open")


@frappe.whitelist(methods=["POST"])
def delete_my_draft_request(doctype, name):
	"""Delete a draft request the current user created and nobody has decided.

	Employees usually hold no delete permission on these doctypes, so the check
	is done here and the delete runs with permissions ignored.
	"""
	if doctype not in WITHDRAWABLE_DOCTYPES:
		frappe.throw(_("{0} cannot be deleted from here.").format(_(doctype)))

	doc = frappe.get_doc(doctype, name)
	if doc.owner != frappe.session.user:
		frappe.throw(_("Only the person who created this request can delete it."), frappe.PermissionError)
	if doc.docstatus != 0:
		frappe.throw(_("Only a draft can be deleted. This one is already submitted."))
	if (doc.get("status") or "").strip() not in UNDECIDED_STATUSES:
		frappe.throw(_("This request is already {0}, so it can no longer be deleted.").format(_(doc.status)))

	frappe.delete_doc(doctype, name, ignore_permissions=True)
	return {"deleted": name}
