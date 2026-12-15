"""A second IN near the shift end is taken as the forgotten OUT."""

from datetime import datetime
from unittest import TestCase

import frappe

from nepal_hrms.custom_code.missed_checkout import missed_checkout

SHIFT_END = datetime(2026, 11, 27, 17, 0)


def _p(name, hh, mm, log_type="IN", att_type="Normal"):
	return frappe._dict(
		name=name,
		log_type=log_type,
		time=datetime(2026, 11, 27, hh, mm),
		custom_attendance_type=att_type,
	)


class TestMissedCheckout(TestCase):
	def test_second_in_after_shift_end_is_the_out(self):
		punches = [_p("a", 9, 33), _p("b", 17, 1)]
		self.assertEqual(missed_checkout(punches, SHIFT_END, 60).name, "b")

	def test_second_in_inside_the_window_before_shift_end(self):
		punches = [_p("a", 9, 33), _p("b", 16, 10)]
		self.assertEqual(missed_checkout(punches, SHIFT_END, 60).name, "b")

	def test_second_in_well_before_shift_end_is_left(self):
		"""IN 09:43, IN 15:36 on a 17:30 shift: not near the end, stays IN."""
		punches = [_p("a", 9, 43), _p("b", 15, 36)]
		self.assertIsNone(missed_checkout(punches, datetime(2026, 11, 27, 17, 30), 60))

	def test_both_punches_near_the_end_are_left(self):
		punches = [_p("a", 16, 30), _p("b", 17, 1)]
		self.assertIsNone(missed_checkout(punches, SHIFT_END, 60))

	def test_only_exactly_two_punches(self):
		self.assertIsNone(missed_checkout([_p("a", 9, 33)], SHIFT_END, 60))
		punches = [_p("a", 9, 33), _p("b", 13, 0, "OUT"), _p("c", 17, 1)]
		self.assertIsNone(missed_checkout(punches, SHIFT_END, 60))

	def test_an_existing_out_is_left(self):
		punches = [_p("a", 9, 33), _p("b", 17, 1, "OUT")]
		self.assertIsNone(missed_checkout(punches, SHIFT_END, 60))

	def test_ooo_work_punches_are_left(self):
		punches = [_p("a", 9, 33), _p("b", 17, 1, att_type="OOO Work")]
		self.assertIsNone(missed_checkout(punches, SHIFT_END, 60))


class TestMissedCheckoutMessage(TestCase):
	def test_message_is_short_and_links_to_a_fix(self):
		from nepal_hrms.custom_code.missed_checkout import missed_checkout_message

		html = missed_checkout_message(_p("b", 17, 1), SHIFT_END, frappe._dict(pwa_route="hr"))
		self.assertIn("<strong>17:01</strong>", html)
		self.assertIn("<s>IN</s> → <strong>OUT</strong>", html)
		self.assertIn("/hr/attendance-requests/new", html)
		self.assertIn("Fri, 11 Mangsir", html)  # 27 Nov 2026 in BS
		text = frappe.utils.strip_html(html)
		self.assertLess(len(text.split()), 25)
