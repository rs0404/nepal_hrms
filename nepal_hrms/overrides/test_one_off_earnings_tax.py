from unittest import TestCase
from unittest.mock import patch

from frappe import _dict

from nepal_hrms.overrides.salary_slip import (
	CustomSalarySlip,
	_earning_skips_tax_projection,
	one_off_taxable_earnings,
)

FLAG = "nepal_hrms.overrides.salary_slip._component_flag"


def row(component, default_amount, amount=None, additional_amount=0, taxable=1):
	return _dict(
		salary_component=component,
		default_amount=default_amount,
		amount=default_amount if amount is None else amount,
		additional_amount=additional_amount,
		is_tax_applicable=taxable,
	)


def ticked(*names):
	return patch(FLAG, side_effect=lambda component, _field: 1 if component in names else 0)


class TestEarningSkipsTaxProjection(TestCase):
	def test_ticked_component(self):
		with ticked("Comission"):
			self.assertTrue(_earning_skips_tax_projection("Comission"))
			self.assertFalse(_earning_skips_tax_projection("Basic Salary - Salary"))

	def test_unticked_overtime_follows_the_box(self):
		with ticked():
			self.assertFalse(_earning_skips_tax_projection("Overtime - Salary"))

	def test_before_the_field_exists_overtime_and_adjustments_are_one_off(self):
		with patch(FLAG, return_value=None):
			for name in ("Overtime", "Overtime - Wages", "Earning Adjustment - Salary"):
				self.assertTrue(_earning_skips_tax_projection(name), name)
			self.assertFalse(_earning_skips_tax_projection("Basic Salary - Salary"))


class TestOneOffTaxableEarnings(TestCase):
	def test_counts_only_ticked_taxable_rows(self):
		earnings = [
			row("Basic Salary - Salary", 30000),
			row("Overtime - Salary", 2696.20),
			row("Comission", 5000, taxable=0),
		]
		with ticked("Overtime - Salary", "Comission"):
			self.assertAlmostEqual(one_off_taxable_earnings(earnings), 2696.20)

	def test_additional_salary_part_is_left_to_stock(self):
		# Stock already treats Additional Salary as one-off; only the structure part counts.
		earnings = [row("Overtime - Salary", 0, amount=1500, additional_amount=500)]
		with ticked("Overtime - Salary"):
			self.assertAlmostEqual(one_off_taxable_earnings(earnings), 1000)


class TestForecastLeavesOneOffEarningsOut(TestCase):
	"""9 periods left: the 8 future months must not repeat this month's overtime."""

	def _slip(self, remaining):
		slip = CustomSalarySlip.__new__(CustomSalarySlip)
		slip.__dict__.update(
			remaining_sub_periods=remaining,
			earnings=[row("Basic Salary - Salary", 30000), row("Overtime - Salary", 2696.20)],
			future_structured_taxable_earnings=(30000 + 2696.20) * (remaining - 1),
			future_structured_taxable_earnings_before_exemption=(30000 + 2696.20) * (remaining - 1),
		)
		return slip

	def _run(self, slip):
		with patch(
			"hrms.payroll.doctype.salary_slip.salary_slip.SalarySlip.compute_current_and_future_taxable_earnings"
		), ticked("Overtime - Salary"):
			CustomSalarySlip.compute_current_and_future_taxable_earnings(slip)

	def test_forecast_repeats_only_regular_pay(self):
		slip = self._slip(9)
		self._run(slip)
		self.assertAlmostEqual(slip.future_structured_taxable_earnings, 30000 * 8)
		self.assertAlmostEqual(slip.future_structured_taxable_earnings_before_exemption, 30000 * 8)

	def test_last_month_of_the_year_has_no_forecast(self):
		slip = self._slip(1)
		self._run(slip)
		self.assertEqual(slip.future_structured_taxable_earnings, 0)
