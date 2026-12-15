# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Compensatory Leave Request: claim days from the holiday-hours pool.

With the pool on (Nepal HRMS Settings), a new request names how many days it
claims (custom_pool_days) instead of the holiday it was earned on. The hours come
out of the pool (custom_code.holiday_work) and the work dates are filled from the
holidays drawn on. A request made before the pool, or with it off, keeps Frappe
HR's rule: one request per run of worked holidays, each Present.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, format_date, get_url_to_list, getdate, today

from hrms.hr.doctype.compensatory_leave_request.compensatory_leave_request import (
	CompensatoryLeaveRequest,
)
from hrms.hr.utils import (
	create_additional_leave_ledger_entry,
	get_leave_period,
	validate_active_employee,
)

from nepal_hrms.custom_code.holiday_work import plan_pool_claim, pool_settings


class CustomCompensatoryLeaveRequest(CompensatoryLeaveRequest):
	def is_pool_claim(self):
		if self.is_new() and not cint(self.custom_pool_claim):
			# A new request is a pool claim while the pool is on, unless it was
			# filled in the old way: dates and no days.
			return pool_settings().enabled and not (
				self.work_from_date and not flt(self.custom_pool_days)
			)
		return bool(cint(self.custom_pool_claim))

	def validate(self):
		if not self.is_pool_claim():
			if not (self.work_from_date and self.work_end_date):
				frappe.throw(_("Work From Date and Work End Date are required."))
			self.custom_pool_claim = 0
			return super().validate()

		validate_active_employee(self.employee)
		if not self.leave_type:
			frappe.throw(_("Leave Type is mandatory"))
		plan_pool_claim(self)

	def _claim_days(self):
		if cint(self.custom_pool_claim):
			return flt(self.custom_pool_days)
		days = (getdate(self.work_end_date) - getdate(self.work_from_date)).days + 1
		return days - 0.5 if self.half_day else days

	def on_submit(self):
		if not cint(self.custom_pool_claim):
			return super().on_submit()

		# Usable from the day it is granted, in the leave period running then.
		days = self._claim_days()
		valid_from = getdate(today())
		company = frappe.db.get_value("Employee", self.employee, "company")
		leave_period = get_leave_period(valid_from, valid_from, company)
		if not leave_period:
			frappe.throw(
				_("No active {0} covers {1}. Please create one first.").format(
					f"<a href='{get_url_to_list('Leave Period')}'>{_('Leave Period')}</a>",
					frappe.bold(format_date(valid_from)),
				),
				title=_("No Leave Period Found"),
			)

		allocation = self.get_existing_allocation(valid_from)
		if allocation:
			allocation.new_leaves_allocated += days
			allocation.validate()
			allocation.db_set("new_leaves_allocated", allocation.total_leaves_allocated)
			allocation.db_set("total_leaves_allocated", allocation.total_leaves_allocated)
			create_additional_leave_ledger_entry(allocation, days, valid_from)
		else:
			allocation = self._create_pool_allocation(leave_period, days, valid_from)
		self.db_set("leave_allocation", allocation.name)

	def _create_pool_allocation(self, leave_period, days, valid_from):
		is_carry_forward = frappe.db.get_value("Leave Type", self.leave_type, "is_carry_forward")
		allocation = frappe.new_doc("Leave Allocation")
		allocation.update(
			{
				"employee": self.employee,
				"employee_name": self.employee_name,
				"leave_type": self.leave_type,
				"from_date": valid_from,
				"to_date": leave_period[0].to_date,
				"carry_forward": cint(is_carry_forward),
				"new_leaves_allocated": days,
				"total_leaves_allocated": days,
				"description": self.reason,
			}
		)
		allocation.insert(ignore_permissions=True)
		allocation.submit()
		return allocation

	def on_cancel(self):
		if not cint(self.custom_pool_claim):
			return super().on_cancel()
		if not self.leave_allocation:
			return
		days = self._claim_days()
		allocation = frappe.get_doc("Leave Allocation", self.leave_allocation)
		allocation.new_leaves_allocated = max(allocation.new_leaves_allocated - days, 0)
		allocation.validate()
		allocation.db_set("new_leaves_allocated", allocation.total_leaves_allocated)
		allocation.db_set("total_leaves_allocated", allocation.total_leaves_allocated)
		create_additional_leave_ledger_entry(allocation, days * -1, getdate(today()))
