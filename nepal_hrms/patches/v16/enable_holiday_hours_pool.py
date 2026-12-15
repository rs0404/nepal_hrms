import frappe


def execute():
	"""Give the existing Settings record the holiday-hours pool defaults.

	A field default only reaches documents created afterwards; every site already
	has this Singleton, so without this the pool would read as off with 0 hours.
	"""
	defaults = {
		"enable_holiday_hours_pool": 1,
		"holiday_pool_min_hours": 2,
		"holiday_pool_hours_per_day": 8,
		"holiday_pool_expiry": "Leave Year",
	}
	for field, value in defaults.items():
		stored = frappe.db.sql(
			"select value from tabSingles where doctype = %s and field = %s",
			("Nepal HRMS Settings", field),
		)
		if not stored or stored[0][0] in (None, ""):
			frappe.db.set_single_value("Nepal HRMS Settings", field, value)
