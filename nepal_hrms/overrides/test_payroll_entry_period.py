from datetime import date
from unittest import TestCase
from unittest.mock import patch

import frappe
from frappe import _dict

from nepal_hrms.overrides.salary_slip import validate_payroll_entry_period

MANGSIR = _dict(start_date=date(2026, 11, 15), end_date=date(2026, 12, 14))


def slip(start, end, payroll_entry="Mangsir 2083 Monthly", docstatus=0):
	return _dict(payroll_entry=payroll_entry, start_date=start, end_date=end, docstatus=docstatus)


class TestPayrollEntryPeriod(TestCase):
	def _check(self, doc, period=MANGSIR):
		with patch("nepal_hrms.overrides.salary_slip.frappe.db.get_value", return_value=period):
			validate_payroll_entry_period(doc)

	def test_same_period_passes(self):
		self._check(slip(date(2026, 11, 15), date(2026, 12, 14)))

	def test_next_month_on_a_mangsir_entry_is_refused(self):
		# What the Connections "+" produced: the period after the last submitted slip.
		with self.assertRaises(frappe.ValidationError):
			self._check(slip(date(2026, 12, 15), date(2027, 1, 12)))

	def test_overlapping_period_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self._check(slip(date(2026, 11, 1), date(2026, 11, 30)))

	def test_a_stub_inside_the_period_passes(self):
		self._check(slip(date(2026, 11, 20), date(2026, 12, 14)))

	def test_missing_dates_are_filled_from_the_entry(self):
		doc = slip(None, None)
		self._check(doc)
		self.assertEqual((doc.start_date, doc.end_date), (MANGSIR.start_date, MANGSIR.end_date))

	def test_unlinked_and_submitted_slips_are_left_alone(self):
		with patch("nepal_hrms.overrides.salary_slip.frappe.db.get_value") as lookup:
			validate_payroll_entry_period(slip(date(2026, 12, 15), date(2027, 1, 12), payroll_entry=None))
			validate_payroll_entry_period(slip(date(2026, 12, 15), date(2027, 1, 12), docstatus=1))
		lookup.assert_not_called()
