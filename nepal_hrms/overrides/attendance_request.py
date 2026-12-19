# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Attendance Request: update existing same-day attendance even when shift names differ.

HRMS only matches Attendance by exact `shift`. Auto-attendance often uses the
assigned shift (e.g. Production Full Time) while the request may carry the
employee default (e.g. Full Time) or be blank. Overlapping / duplicate
Attendance errors then block submit for an Absent day that already has a row.

Also supports Open / Approved / Rejected approval status with rejection reason.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, format_date, get_link_to_form, getdate

from erpnext.setup.doctype.employee.employee import is_holiday

from hrms.hr.doctype.attendance.attendance import has_overlapping_timings
from hrms.hr.doctype.attendance_request.attendance_request import AttendanceRequest


def _prevent_self_attendance_request_approval() -> bool:
	if not frappe.db.exists("DocType", "Nepal HRMS Settings"):
		return True
	meta = frappe.get_meta("Nepal HRMS Settings")
	if not meta.has_field("prevent_self_attendance_request_approval"):
		return True
	value = frappe.db.get_single_value(
		"Nepal HRMS Settings", "prevent_self_attendance_request_approval"
	)
	return True if value is None else bool(cint(value))


def _can_approve_attendance_request(employee: str, on_date=None) -> bool:
	"""The employee's Leave Approver or anyone above them in Reports To.

	Self-approval needs an Allow Self-Approval policy escape, or the site's
	prevent-self setting off. See approval_authority.
	"""
	from nepal_hrms.custom_code.approval_authority import can_approve

	return can_approve(
		employee,
		on_date=on_date,
		site_allows_self=not _prevent_self_attendance_request_approval(),
	)


def _assert_can_approve_attendance_request(doc):
	from nepal_hrms.custom_code.approval_authority import assert_can_approve

	assert_can_approve(
		doc.employee,
		_("Attendance Request"),
		on_date=doc.from_date,
		site_allows_self=not _prevent_self_attendance_request_approval(),
	)


class CustomAttendanceRequest(AttendanceRequest):
	def validate(self):
		super().validate()
		if not (self.explanation or "").strip():
			frappe.throw(_("Explanation is required."))
		if not self.status:
			self.status = "Open"
		if self.status == "Rejected" and not (self.custom_rejection_reason or "").strip():
			frappe.throw(_("Rejection Reason is required when status is Rejected"))
		if self.status != "Rejected":
			self.custom_rejection_reason = None
		# Deciding a request is the approver chain's call. Checked only when the
		# decision changes, so later system saves of a decided request pass.
		if (
			self.status in ("Approved", "Rejected")
			and not self.flags.ignore_permissions
			and (self.is_new() or self.has_value_changed("status"))
		):
			_assert_can_approve_attendance_request(self)

	def validate_no_attendance_to_create(self):
		# Stock refuses any save once every day already has the status asked
		# for -- typically auto attendance marked the day Present after the
		# request was filed. A rejection creates nothing, so that is no reason
		# to refuse it, and rejecting is how such a request leaves the list.
		if self.status == "Rejected":
			return
		super().validate_no_attendance_to_create()

	def before_submit(self):
		# Submitting is approving. Covers self-submission too: an employee may
		# only submit their own with an Allow Self-Approval escape.
		if not self.flags.ignore_permissions:
			_assert_can_approve_attendance_request(self)
		if self.status == "Rejected":
			frappe.throw(_("Cannot submit a Rejected Attendance Request"))
		# Submitting an Open request implies approval
		if self.status in (None, "", "Open"):
			self.status = "Approved"

	def should_mark_attendance(self, attendance_date: str) -> bool:
		"""Stock skips holidays so a request never creates attendance on one.

		But punching in on a holiday makes auto attendance write a row anyway
		(older rows say Absent: the shift threshold ran on holidays too). Skipping
		that day left the Absent standing under an approved request, so update an
		Absent / Half Day row on a holiday; still create nothing where there is none.
		"""
		if self._holiday_with_attendance(attendance_date):
			return True
		return super().should_mark_attendance(attendance_date)

	def _holiday_with_attendance(self, attendance_date) -> bool:
		"""A skipped holiday whose submitted Attendance says Absent or Half Day.

		Rest-day rows (Holiday, Weekly Off) and days already worked stay as they are.
		"""
		return bool(
			not self.include_holidays
			and is_holiday(self.employee, attendance_date)
			and not self.has_leave_record(attendance_date)
			and frappe.db.exists(
				"Attendance",
				{
					"employee": self.employee,
					"attendance_date": getdate(attendance_date),
					"docstatus": 1,
					"status": ("in", ("Absent", "Half Day")),
				},
			)
		)

	@frappe.whitelist()
	def get_attendance_warnings(self) -> list:
		# Tell the truth about holidays should_mark_attendance now overwrites.
		warnings = super().get_attendance_warnings()
		for warning in warnings:
			if warning.get("reason") != "Holiday" or not self._holiday_with_attendance(warning["date"]):
				continue
			attendance = self.get_attendance_doc(warning["date"])
			if not attendance:
				continue
			if self.status_unchanged(warning["date"]):
				warning.update(reason="Attendance status unchanged", action="Skip")
			else:
				warning.update(
					reason="Attendance already marked", record=attendance.name, action="Overwrite"
				)
		return warnings

	def get_attendance_doc(self, attendance_date: str):
		"""Prefer exact shift match; else reuse same-day attendance (overlapping / only row)."""
		day = getdate(attendance_date)
		base = {
			"employee": self.employee,
			"attendance_date": day,
			"docstatus": ("!=", 2),
		}

		if self.shift:
			exact = frappe.db.exists("Attendance", {**base, "shift": self.shift})
			if exact:
				return frappe.get_doc("Attendance", exact)

		rows = frappe.get_all(
			"Attendance",
			filters=base,
			fields=["name", "shift", "status"],
			order_by="creation asc",
		)
		if not rows:
			return None

		# No shift on the request — update the day's attendance
		if not self.shift:
			return frappe.get_doc("Attendance", rows[0].name)

		for row in rows:
			existing_shift = row.shift
			if not existing_shift or has_overlapping_timings(self.shift, existing_shift):
				return frappe.get_doc("Attendance", row.name)

		# Single attendance that day (typical Absent / Present) — update it
		if len(rows) == 1:
			return frappe.get_doc("Attendance", rows[0].name)

		return None

	def create_or_update_attendance(self, date: str):
		"""Always update an existing same-day Attendance instead of inserting a duplicate."""
		doc = self.get_attendance_doc(date)
		status = self.get_attendance_status(date)

		# Safety net: any same-day row (HRMS empty-shift lookup misses assigned shifts)
		if not doc:
			name = frappe.db.exists(
				"Attendance",
				{
					"employee": self.employee,
					"attendance_date": getdate(date),
					"docstatus": ("!=", 2),
				},
			)
			if name:
				doc = frappe.get_doc("Attendance", name)

		if doc:
			old_status = doc.status
			updates = {"attendance_request": self.name}
			if old_status != status:
				updates["status"] = status
				if status == "Half Day":
					updates["half_day_status"] = "Absent"

			doc.db_set(updates, update_modified=True)

			if old_status != status:
				if status == "Half Day":
					text = _(
						"Changed the status from {0} to {1} and Status for Other Half to {2} via Attendance Request"
					).format(frappe.bold(old_status), frappe.bold(status), frappe.bold("Absent"))
				else:
					text = _("Changed the status from {0} to {1} via Attendance Request").format(
						frappe.bold(old_status), frappe.bold(status)
					)
				doc.add_comment(comment_type="Info", text=text)
				frappe.msgprint(
					_("Updated status from {0} to {1} for date {2} in the attendance record {3}").format(
						frappe.bold(old_status),
						frappe.bold(status),
						frappe.bold(format_date(date)),
						get_link_to_form("Attendance", doc.name),
					),
					title=_("Attendance Updated"),
				)

			# db_set bypasses the Attendance validate hook, so the C&R flags on this
			# row would stay stale and the next period sweep would flip the status we
			# just wrote straight back to Half Day. Refresh them explicitly.
			#
			# update_status=False is load-bearing: the request's status must win over
			# the penalty engine. post_comment=False because this method already wrote
			# its own timeline comment above; it also suppresses the internal sweep,
			# hence the explicit call, whose current_name makes it skip this row while
			# re-indexing the rest of the period.
			self._refresh_cnr_flags(doc)
			return

		# No existing row — create new (original HRMS path)
		doc = frappe.new_doc("Attendance")
		doc.employee = self.employee
		doc.attendance_date = date
		doc.shift = self.shift
		doc.company = self.company
		doc.attendance_request = self.name
		doc.status = status
		doc.half_day_status = "Absent" if status == "Half Day" else None
		doc.insert(ignore_permissions=True)
		doc.submit()

	def _refresh_cnr_flags(self, doc):
		"""Recompute C&R flags on a row we updated via db_set, keeping our status."""
		from nepal_hrms.custom_code.attendance_policy import (
			recompute_attendance_late_early,
			sync_month_pool_penalties,
		)

		try:
			recompute_attendance_late_early(doc.name, update_status=False, post_comment=False)
			sync_month_pool_penalties(self.employee, getdate(doc.attendance_date), current_name=doc.name)
		except Exception:
			# Never fail an Attendance Request submission over a C&R refresh.
			frappe.log_error(frappe.get_traceback(), "Nepal HRMS: C&R refresh after Attendance Request")


@frappe.whitelist()
def can_approve_attendance_request(employee=None, name=None):
	"""Whether current user may approve/reject this Attendance Request."""
	if name and not employee:
		employee = frappe.db.get_value("Attendance Request", name, "employee")
	if not employee:
		return False
	on_date = frappe.db.get_value("Attendance Request", name, "from_date") if name else None
	return _can_approve_attendance_request(employee, on_date)


@frappe.whitelist()
def set_attendance_request_approval(name, status, rejection_reason=None):
	"""Approve or reject an Attendance Request from bshrms (with optional reason)."""
	status = (status or "").strip()
	if status not in ("Approved", "Rejected"):
		frappe.throw(_("Invalid status"))

	doc = frappe.get_doc("Attendance Request", name)
	if doc.docstatus != 0:
		frappe.throw(_("Only draft Attendance Requests can be approved or rejected"))

	if not _can_approve_attendance_request(doc.employee, doc.from_date):
		frappe.throw(_("Not permitted to approve or reject this Attendance Request"), frappe.PermissionError)

	if status == "Rejected":
		reason = (rejection_reason or "").strip()
		if not reason:
			frappe.throw(_("Rejection Reason is required"))
		doc.status = "Rejected"
		doc.custom_rejection_reason = reason
	else:
		doc.status = "Approved"
		doc.custom_rejection_reason = None

	doc.save(ignore_permissions=True)
	return {"name": doc.name, "status": doc.status}
