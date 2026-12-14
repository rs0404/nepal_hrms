import frappe


def execute():
	"""Switch the missed check-out correction on for the existing Settings record.

	A field default only reaches documents created afterwards, and every site
	already has this Singleton, so the new boxes would read 0 without this.
	"""
	defaults = {
		"auto_correct_missed_checkout": 1,
		"missed_checkout_window_mins": 60,
		"notify_missed_checkout_on_raven": 1,
	}
	for field, value in defaults.items():
		# get_single_value casts a missing Check to 0, so ask tabSingles directly:
		# only a field that was never saved takes the default.
		stored = frappe.db.sql(
			"select value from tabSingles where doctype = %s and field = %s",
			("Nepal HRMS Settings", field),
		)
		if not stored or stored[0][0] in (None, ""):
			frappe.db.set_single_value("Nepal HRMS Settings", field, value)
