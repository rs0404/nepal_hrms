from datetime import date
from unittest import TestCase
from unittest.mock import patch

from frappe.utils import add_days, getdate

from nepal_hrms.custom_code.attendance_holiday import (
	_day_is_full_leave_or_absent,
)
from nepal_hrms.custom_code.sandwich_leave import (
	day_is_full_leave_or_absent_for_sandwich,
	evaluate_leave_sandwich,
	holiday_already_taken,
)


class TestEvaluateLeaveSandwich(TestCase):
	"""Unit tests with mocked holiday calendar and leave anchors."""

	def _run(
		self,
		holidays,
		leave_anchor_days,
		from_date,
		to_date,
		current_leave=None,
		taken_holidays=(),
	):
		holiday_set = {getdate(d) for d in holidays}
		taken_set = {getdate(d) for d in taken_holidays}

		def _is_holiday(_employee, day):
			return getdate(day) in holiday_set

		def _adjacent(_employee, day, direction=-1):
			curr = add_days(getdate(day), direction)
			for _ in range(366):
				if getdate(curr) not in holiday_set:
					return getdate(curr)
				curr = add_days(curr, direction)
			return getdate(curr)

		def _anchor(_employee, day, ctx):
			d = getdate(day)
			if ctx and ctx.get("from_date") and ctx.get("to_date"):
				if getdate(ctx["from_date"]) <= d <= getdate(ctx["to_date"]):
					return True
			return d in {getdate(x) for x in leave_anchor_days}

		with patch(
			"nepal_hrms.custom_code.sandwich_leave.is_holiday_or_weekend",
			side_effect=_is_holiday,
		), patch(
			"nepal_hrms.custom_code.sandwich_leave.get_adjacent_working_day",
			side_effect=_adjacent,
		), patch(
			"nepal_hrms.custom_code.sandwich_leave.day_is_full_leave_or_absent_for_sandwich",
			side_effect=_anchor,
		), patch(
			"nepal_hrms.custom_code.sandwich_leave.holiday_already_taken",
			side_effect=lambda _employee, day, _ctx=None: getdate(day) in taken_set,
		):
			return evaluate_leave_sandwich(
				"EMP-001", from_date, to_date, current_leave=current_leave
			)

	def test_mon_tue_after_weekend_with_present_friday_not_violation(self):
		"""HR-LAP-2026-00362-like: Fri present, Mon–Tue leave, Wed leave elsewhere."""
		result = self._run(
			holidays=[date(2026, 8, 22), date(2026, 8, 23)],
			leave_anchor_days=[date(2026, 8, 26), date(2026, 8, 27), date(2026, 8, 28)],
			from_date=date(2026, 8, 24),
			to_date=date(2026, 8, 25),
			current_leave={
				"name": "HR-LAP-2026-00362",
				"from_date": date(2026, 8, 24),
				"to_date": date(2026, 8, 25),
			},
		)
		self.assertFalse(result["violation"])
		self.assertTrue(result["warning"])

	def test_classic_friday_mon_split_weekend_is_violation(self):
		result = self._run(
			holidays=[date(2026, 8, 22), date(2026, 8, 23)],
			leave_anchor_days=[date(2026, 8, 24)],
			from_date=date(2026, 8, 21),
			to_date=date(2026, 8, 21),
			current_leave={
				"name": "LAP-FRI",
				"from_date": date(2026, 8, 21),
				"to_date": date(2026, 8, 21),
			},
		)
		self.assertTrue(result["violation"])
		self.assertIn("2026-08-22", result["holiday_span"])

	@patch(
		"nepal_hrms.custom_code.sandwich_leave._day_is_full_leave_or_absent",
		return_value=False,
	)
	def test_current_application_dates_count_as_leave_anchors(self, _attendance_anchor):
		from nepal_hrms.custom_code.sandwich_leave import (
			day_is_full_leave_or_absent_for_sandwich,
		)

		ctx = {
			"name": "LAP-DRAFT",
			"from_date": date(2026, 8, 24),
			"to_date": date(2026, 8, 25),
		}
		self.assertTrue(
			day_is_full_leave_or_absent_for_sandwich("EMP-001", date(2026, 8, 24), ctx)
		)
		self.assertFalse(
			day_is_full_leave_or_absent_for_sandwich("EMP-001", date(2026, 8, 24), None)
		)

	@patch(
		"nepal_hrms.custom_code.attendance_holiday.covering_leave_application",
		return_value=None,
	)
	@patch(
		"nepal_hrms.custom_code.attendance_holiday.frappe.db.get_value",
		return_value=None,
	)
	def test_sandwich_anchor_queries_submitted_attendance_only(
		self, get_attendance, _covering_leave
	):
		self.assertFalse(
			_day_is_full_leave_or_absent("EMP-001", date(2026, 8, 24))
		)
		self.assertEqual(get_attendance.call_args.args[1]["docstatus"], 1)

	def test_pre_existing_sandwich_elsewhere_does_not_block(self):
		"""HR-LAP for 2026-07-16 must not trip on the 07-24/07-27 sandwich."""
		result = self._run(
			holidays=[
				date(2026, 7, 18),
				date(2026, 7, 19),
				date(2026, 7, 25),
				date(2026, 7, 26),
			],
			leave_anchor_days=[
				date(2026, 7, 17),
				date(2026, 7, 23),
				date(2026, 7, 24),
				date(2026, 7, 27),
				date(2026, 7, 28),
			],
			from_date=date(2026, 7, 16),
			to_date=date(2026, 7, 16),
			current_leave={
				"name": "LAP-NEW",
				"from_date": date(2026, 7, 16),
				"to_date": date(2026, 7, 16),
			},
		)
		self.assertFalse(result["violation"])
		self.assertEqual(result["uncovered_holidays"], [])

	def test_sandwich_anchored_by_this_application_still_blocks(self):
		"""Same calendar, but the application itself is the Friday anchor."""
		result = self._run(
			holidays=[date(2026, 7, 25), date(2026, 7, 26)],
			leave_anchor_days=[date(2026, 7, 27)],
			from_date=date(2026, 7, 24),
			to_date=date(2026, 7, 24),
			current_leave={
				"name": "LAP-FRI",
				"from_date": date(2026, 7, 24),
				"to_date": date(2026, 7, 24),
			},
		)
		self.assertTrue(result["violation"])
		self.assertEqual(
			result["uncovered_holidays"], ["2026-07-25", "2026-07-26"]
		)

	def test_weekend_already_on_leave_is_not_uncovered(self):
		"""HR-LAP-2026-00529-like: Mon-Fri leave, the weekend on its own approved
		leave, then a new Mon-Fri leave. Nothing between them is left uncovered."""
		result = self._run(
			holidays=[date(2026, 11, 28), date(2026, 11, 29)],
			leave_anchor_days=[date(2026, 11, 27)],
			from_date=date(2026, 11, 30),
			to_date=date(2026, 12, 4),
			current_leave={"from_date": date(2026, 11, 30), "to_date": date(2026, 12, 4)},
			taken_holidays=[date(2026, 11, 28), date(2026, 11, 29)],
		)
		self.assertFalse(result["violation"])
		self.assertEqual(result["uncovered_holidays"], [])

	def test_only_the_untaken_weekend_day_is_uncovered(self):
		result = self._run(
			holidays=[date(2026, 11, 28), date(2026, 11, 29)],
			leave_anchor_days=[date(2026, 11, 27)],
			from_date=date(2026, 11, 30),
			to_date=date(2026, 12, 4),
			current_leave={"from_date": date(2026, 11, 30), "to_date": date(2026, 12, 4)},
			taken_holidays=[date(2026, 11, 28)],
		)
		self.assertTrue(result["violation"])
		self.assertEqual(result["uncovered_holidays"], ["2026-11-29"])


class TestPendingLeaveAnchors(TestCase):
	"""Fri on one application and Mon on another: the first may still be open."""

	FRI, SAT = date(2026, 11, 27), date(2026, 11, 28)

	def _anchor(self, pending, day, current=None):
		with patch(
			"nepal_hrms.custom_code.sandwich_leave._day_is_full_leave_or_absent",
			return_value=False,
		), patch(
			"nepal_hrms.custom_code.sandwich_leave.frappe.get_all", return_value=pending
		) as get_all:
			result = day_is_full_leave_or_absent_for_sandwich("EMP-001", day, current)
		return result, get_all

	def test_open_full_day_leave_is_an_anchor(self):
		result, _q = self._anchor([{"half_day": 0, "half_day_date": None}], self.FRI)
		self.assertTrue(result)

	def test_open_half_day_on_that_date_is_not(self):
		result, _q = self._anchor([{"half_day": 1, "half_day_date": self.FRI}], self.FRI)
		self.assertFalse(result)

	def test_no_pending_leave(self):
		result, _q = self._anchor([], self.FRI)
		self.assertFalse(result)

	def test_the_application_being_saved_is_left_out(self):
		_result, get_all = self._anchor([], self.FRI, {"name": "HR-LAP-1"})
		self.assertEqual(get_all.call_args.kwargs["filters"]["name"], ["!=", "HR-LAP-1"])

	def test_weekend_on_an_open_leave_is_already_taken(self):
		with patch(
			"nepal_hrms.custom_code.sandwich_leave._day_is_full_leave_or_absent",
			return_value=False,
		), patch(
			"nepal_hrms.custom_code.sandwich_leave.frappe.get_all",
			return_value=[{"half_day": 0, "half_day_date": None}],
		):
			self.assertTrue(holiday_already_taken("EMP-001", self.SAT))
