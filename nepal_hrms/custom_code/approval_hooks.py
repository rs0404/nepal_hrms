# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Approval checks for Leave Application, Shift Request and Compensatory Leave.

Late / Early / OOO and Attendance Request carry their own checks; all of them
share the rule in approval_authority.
"""

import frappe
from frappe import _
from frappe.utils import cint

from nepal_hrms.custom_code.approval_authority import LEAVE, SHIFT, assert_can_approve

DECISIONS = ("Approved", "Rejected")


def _decision_changed(doc):
	return doc.status in DECISIONS and (doc.is_new() or doc.has_value_changed("status"))


# Leave's setting is stored in HR Settings, which Frappe HR's own form also
# reads; Nepal HRMS Settings shows it as this field and keeps the two equal.
LEAVE_SELF_APPROVAL_FIELD = "prevent_self_leave_application_approval"


def _prevent_self_leave_approval():
	value = frappe.db.get_single_value("HR Settings", "prevent_self_leave_approval")
	return True if value is None else bool(cint(value))


def _prevent_self_shift_approval():
	if not frappe.get_meta("Nepal HRMS Settings").has_field("prevent_self_shift_request_approval"):
		return True
	# get_single_value reads a never-saved Check as 0; never saved means the default, on.
	value = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = %s",
		("Nepal HRMS Settings", "prevent_self_shift_request_approval"),
	)
	return True if not value else bool(cint(value[0][0]))


def sync_self_leave_approval_from_hr_settings(doc, method=None):
	"""HR Settings on_update: mirror the box into Nepal HRMS Settings."""
	if not frappe.get_meta("Nepal HRMS Settings").has_field(LEAVE_SELF_APPROVAL_FIELD):
		return
	frappe.db.set_single_value(
		"Nepal HRMS Settings", LEAVE_SELF_APPROVAL_FIELD, cint(doc.prevent_self_leave_approval)
	)


def check_leave_application_approval(doc, on_submit=False):
	if doc.flags.ignore_permissions:
		return
	from frappe.model.workflow import get_workflow_name

	# A workflow decides who may move the state; it owns approval then.
	if get_workflow_name("Leave Application"):
		return
	if not on_submit and not _decision_changed(doc):
		return
	assert_can_approve(
		doc.employee,
		_("Leave Application"),
		kind=LEAVE,
		on_date=doc.from_date,
		site_allows_self=not _prevent_self_leave_approval(),
	)


def validate_shift_request_approval(doc, method=None):
	if doc.flags.ignore_permissions or not _decision_changed(doc):
		return
	assert_can_approve(
		doc.employee,
		_("Shift Request"),
		kind=SHIFT,
		on_date=doc.from_date,
		site_allows_self=not _prevent_self_shift_approval(),
	)


def before_submit_shift_request(doc, method=None):
	if doc.flags.ignore_permissions:
		return
	assert_can_approve(
		doc.employee,
		_("Shift Request"),
		kind=SHIFT,
		on_date=doc.from_date,
		site_allows_self=not _prevent_self_shift_approval(),
	)


def _assert_can_approve_compensatory_leave(doc):
	assert_can_approve(
		doc.employee,
		_("Compensatory Leave Request"),
		kind=LEAVE,
		on_date=doc.work_from_date,
	)


def validate_compensatory_leave_request(doc, method=None):
	"""Open / Approved / Rejected, as on Attendance Request. A rejection is final as a draft."""
	if not doc.meta.has_field("status"):
		return
	if not doc.status:
		doc.status = "Open"
	if doc.status == "Rejected" and not (doc.get("custom_rejection_reason") or "").strip():
		frappe.throw(_("Rejection Reason is required when status is Rejected"))
	if doc.status != "Rejected" and doc.meta.has_field("custom_rejection_reason"):
		doc.custom_rejection_reason = None
	# Deciding is the approver chain's call. Checked only when the decision
	# changes, so later system saves of a decided request pass.
	if not doc.flags.ignore_permissions and _decision_changed(doc):
		_assert_can_approve_compensatory_leave(doc)


def before_submit_compensatory_leave_request(doc, method=None):
	"""Submitting the request is what grants the leave, so it is the approval."""
	if not doc.flags.ignore_permissions:
		_assert_can_approve_compensatory_leave(doc)
	if doc.meta.has_field("status"):
		if doc.status == "Rejected":
			frappe.throw(_("Cannot submit a Rejected Compensatory Leave Request"))
		# Submitting an Open request implies approval.
		doc.status = "Approved"
