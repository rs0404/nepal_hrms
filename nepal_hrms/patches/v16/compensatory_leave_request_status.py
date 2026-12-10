import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	"""Give Compensatory Leave Request the Open / Approved / Rejected status.

	Patches run before after_migrate syncs custom fields, so the fields are made
	here. A submitted request was approved, and a cancelled one had been, so both
	read Approved (the PWA shows a cancelled one as Cancelled from its docstatus).
	"""
	from nepal_hrms.custom_field import COMPENSATORY_LEAVE_STATUS_FIELDS

	if not frappe.db.exists("DocType", "Compensatory Leave Request"):
		return
	create_custom_fields(
		{
			"Compensatory Leave Request": [
				{**field, "module": "Nepal HRMS"} for field in COMPENSATORY_LEAVE_STATUS_FIELDS
			]
		},
		update=True,
	)
	# Adding the column fills every row with its default, Open, so a submitted
	# request reads Open here. Submitting always sets Approved from now on.
	table = "tabCompensatory Leave Request"
	frappe.db.sql(f"update `{table}` set status = 'Approved' where docstatus > 0")
	frappe.db.sql(f"update `{table}` set status = 'Open' where docstatus = 0 and ifnull(status, '') = ''")
