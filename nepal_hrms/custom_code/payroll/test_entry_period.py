from datetime import date
from unittest import TestCase
from unittest.mock import patch

from frappe import _dict

from nepal_hrms.custom_code.payroll import entry_period

LABELS = [
	"Baishakh (बैशाख)", "Jestha (जेष्ठ)", "Ashadh (आषाढ)", "Shrawan (श्रावण)", "Bhadra (भाद्र)",
	"Ashwin (आश्विन)", "Kartik (कार्तिक)", "Mangsir (मंसिर)", "Poush (पौष)", "Magh (माघ)",
	"Falgun (फाल्गुन)", "Chaitra (चैत्र)",
]
CUSTOM_29 = _dict(payroll_period_basis="Custom Day Range", payroll_period_start_day=29)
WHOLE_MONTH = _dict(payroll_period_basis="Nepali Month")


class EntryPeriodCase(TestCase):
	settings = CUSTOM_29

	def setUp(self):
		for target, value in (
			("nepal_hrms.custom_code.payroll.entry_period.month_labels", LABELS),
			("nepal_hrms.custom_code.payroll.period.get_settings", self.settings),
		):
			patcher = patch(target, return_value=value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def last_entry(self, entry):
		patcher = patch("nepal_hrms.custom_code.payroll.entry_period.last_payroll_entry", return_value=entry)
		patcher.start()
		self.addCleanup(patcher.stop)


class TestNextPeriod(EntryPeriodCase):
	def test_period_after_the_last_entry(self):
		self.last_entry(_dict(name="Kartik 2083 Monthly", end_date=date(2026, 11, 14)))
		period = entry_period.next_period("Yarsa Tech Pvt. Ltd.")
		self.assertEqual((period["start_date"], period["end_date"]), ("2026-11-15", "2026-12-14"))
		self.assertEqual(period["month_label"], "Mangsir (मंसिर)")
		self.assertEqual(period["after_entry"], "Kartik 2083 Monthly")

	def test_no_entry_yet_uses_the_period_containing_today(self):
		self.last_entry(None)
		period = entry_period.next_period("New Co", today=date(2026, 12, 16))
		self.assertEqual((period["start_date"], period["end_date"]), ("2026-12-15", "2027-01-12"))
		self.assertEqual(period["month_label"], "Poush (पौष)")
		self.assertIsNone(period["after_entry"])


class TestPeriodForMonth(EntryPeriodCase):
	def test_picked_month_follows_the_29th_to_28th_setting(self):
		period = entry_period.period_for_month("Mangsir (मंसिर)", date(2026, 12, 16))
		self.assertEqual((period["start_date"], period["end_date"]), ("2026-11-15", "2026-12-14"))

	def test_unknown_label(self):
		self.assertEqual(entry_period.period_for_month("Mangsir", date(2026, 12, 16)), {})


class TestPeriodForMonthWholeMonth(EntryPeriodCase):
	settings = WHOLE_MONTH

	def test_nepali_month_basis_gives_the_whole_month(self):
		period = entry_period.period_for_month("Mangsir (मंसिर)", date(2026, 12, 16))
		self.assertEqual((period["start_date"], period["end_date"]), ("2026-11-17", "2026-12-15"))


class TestMonthForDates(EntryPeriodCase):
	def test_exact_period(self):
		self.assertEqual(entry_period.month_for_dates("2026-11-15", "2026-12-14"), "Mangsir (मंसिर)")

	def test_dates_that_are_not_one_period(self):
		self.assertEqual(entry_period.month_for_dates("2026-11-17", "2026-12-15"), "")
		self.assertEqual(entry_period.month_for_dates("2026-11-15", "2026-12-10"), "")
