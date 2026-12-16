"""Stop forecasting overtime and one-off adjustments for the rest of the year.

Income tax estimates the year by repeating this month's structure earnings for
every remaining month, so one month of overtime was counted once per remaining
month. The "Varies Month to Month" checkbox now works on earnings too; tick it
on the overtime and earning adjustment components nepal_hrms creates. Other
one-off earnings (commission, leave encashment, ...) are site-specific and are
left for each site to tick.

The field is created here as well: patches run before after_migrate creates
custom fields.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from nepal_hrms.custom_field import SALARY_COMPONENT_DEDUCTION_FLAGS
from nepal_hrms.overrides.salary_slip import ONE_OFF_EARNING_ROOTS, _matches_component


def execute():
	create_custom_fields({"Salary Component": SALARY_COMPONENT_DEDUCTION_FLAGS}, update=True)

	for name in frappe.get_all("Salary Component", filters={"type": "Earning"}, pluck="name"):
		if _matches_component(name, ONE_OFF_EARNING_ROOTS):
			frappe.db.set_value("Salary Component", name, "custom_skip_tax_projection", 1)
