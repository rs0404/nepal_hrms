# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see license.txt

from unittest import TestCase
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from nepal_hrms.custom_code import holiday_work as hw


def _entry(day, hours, expires):
	return frappe._dict(
		attendance=f"ATT-{day}",
		date=getdate(day),
		hours=hours,
		left=hours,
		expires=getdate(expires) if expires else None,
	)


class TestPoolConsumption(TestCase):
	def test_takes_soonest_to_lapse_first(self):
		entries = [
			_entry("2026-11-29", 5, "2027-07-16"),
			_entry("2026-12-06", 6, "2026-12-31"),
		]
		used = hw._consume(entries, 8, getdate("2026-12-16"))
		self.assertEqual([(e.date.day, take) for e, take in used], [(6, 6), (29, 2)])
		self.assertEqual(entries[0].left, 3)
		self.assertEqual(entries[1].left, 0)

	def test_lapsed_and_future_hours_are_not_used(self):
		entries = [
			_entry("2026-09-01", 8, "2026-11-30"),  # lapsed
			_entry("2026-12-20", 8, None),  # after the claim date
			_entry("2026-12-06", 3, None),
		]
		used = hw._consume(entries, 8, getdate("2026-12-16"))
		self.assertEqual([(e.date.day, take) for e, take in used], [(6, 3)])

	def test_expiry_rules(self):
		day = getdate("2026-11-29")
		self.assertIsNone(hw.expiry_date("E", day, "Never"))
		self.assertEqual(hw.expiry_date("E", day, "90 Days"), getdate("2027-02-27"))
		self.assertEqual(hw.expiry_date("E", day, "3 Months"), getdate("2027-02-28"))
		self.assertEqual(hw.expiry_date("E", day, "6 Months"), getdate("2027-05-29"))
		with patch(
			"nepal_hrms.api.attendance_calendar._default_payroll_window",
			return_value=(getdate("2026-11-15"), getdate("2026-12-14")),
		):
			self.assertEqual(hw.expiry_date("E", day, "Same Month"), getdate("2026-12-14"))


class TestApplyHolidayWork(TestCase):
	def _doc(self, status, hours=3.5, ooo=0.5):
		doc = frappe._dict(
			employee="E",
			attendance_date="2026-11-29",
			status=status,
			working_hours=hours,
			custom_ooo_hours=ooo,
			leave_type=None,
			half_day_status="Absent",
			name="ATT-1",
		)
		return doc

	def _run(self, doc, is_holiday=True, checkins=True, leave=None, sandwiched=False):
		with (
			patch.object(hw, "holiday_info", return_value=frappe._dict(is_holiday=is_holiday, weekly_off=True)),
			patch.object(hw, "has_checkins", return_value=checkins),
			patch.object(hw, "covering_leave_application", return_value=leave),
			patch.object(hw, "is_sandwiched", return_value=sandwiched),
			patch.object(hw, "_fields_ready", return_value=True),
		):
			return hw.apply_holiday_work(doc)

	def test_short_sunday_is_present_and_marked(self):
		doc = self._doc("Absent")
		self.assertTrue(self._run(doc))
		self.assertEqual(doc.status, "Present")
		self.assertIsNone(doc.half_day_status)
		self.assertEqual(doc.custom_holiday_work, 1)
		self.assertEqual(doc.custom_holiday_work_hours, 4.0)

	def test_half_day_on_holiday_becomes_present(self):
		doc = self._doc("Half Day")
		self._run(doc)
		self.assertEqual(doc.status, "Present")

	def test_working_day_is_not_marked(self):
		doc = self._doc("Absent")
		self.assertFalse(self._run(doc, is_holiday=False))
		self.assertEqual(doc.status, "Absent")
		self.assertEqual(doc.custom_holiday_work, 0)

	def test_no_punches_sandwich_or_leave_are_not_holiday_work(self):
		for kwargs in ({"checkins": False}, {"sandwiched": True}, {"leave": frappe._dict(name="LA")}):
			doc = self._doc("Absent")
			self.assertFalse(self._run(doc, **kwargs), kwargs)
			self.assertEqual(doc.status, "Absent")
			self.assertEqual(doc.custom_holiday_work, 0)


class TestPoolBalanceDays(TestCase):
	def test_days_in_half_steps(self):
		settings = frappe._dict(enabled=True, min_hours=2, hours_per_day=8, expiry="Never")
		entries = [_entry("2026-11-29", 5, None), _entry("2026-12-06", 6.5, None)]
		for e in entries:
			e.valid = True
		with (
			patch.object(hw, "pool_settings", return_value=settings),
			patch.object(hw, "pool_ledger", return_value=entries),
		):
			balance = hw.pool_balance("E", "2026-12-16")
		self.assertEqual(balance.hours, 11.5)
		self.assertEqual(balance.days, 1.0)
