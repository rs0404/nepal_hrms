from datetime import date
from unittest import TestCase
from unittest.mock import patch

from frappe import _dict

from nepal_hrms.overrides.salary_slip import count_sandwich_holiday_absents


class TestSalarySlipSandwichAbsents(TestCase):
    def setUp(self):
        patcher = patch(
            "nepal_hrms.custom_code.attendance_holiday.covering_leave_application",
            return_value=None,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        worked = patch("nepal_hrms.overrides.salary_slip.frappe.get_all", return_value=[])
        self.worked = worked.start()
        self.addCleanup(worked.stop)
        self.holidays = [date(2026, 7, 25), date(2026, 7, 26)]
        self.rows = [
            _dict(attendance_date=date(2026, 7, 24), status="On Leave"),
            _dict(attendance_date=date(2026, 7, 25), status="Absent"),
            _dict(attendance_date=date(2026, 7, 26), status="Absent"),
            _dict(attendance_date=date(2026, 7, 27), status="On Leave"),
        ]

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_counts_sandwiched_holiday_absents(self, _enabled, _sandwiched):
        extra = count_sandwich_holiday_absents("HR-EMP-00013", self.rows, self.holidays)
        self.assertEqual(extra, 2)

    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=False)
    def test_skips_when_sandwich_rule_disabled(self, _enabled):
        extra = count_sandwich_holiday_absents("HR-EMP-00013", self.rows, self.holidays)
        self.assertEqual(extra, 0)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_skips_when_payroll_already_counts_holiday_attendance(self, _enabled, _sandwiched):
        extra = count_sandwich_holiday_absents(
            "HR-EMP-00013",
            self.rows,
            self.holidays,
            already_counting_holiday_attendance=True,
        )
        self.assertEqual(extra, 0)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_counts_unmarked_sandwiched_weekend(self, _enabled, _sandwiched):
        # Absent Fri and Mon, nothing recorded for Sat-Sun: both are charged.
        rows = [self.rows[0], self.rows[3]]
        self.assertEqual(count_sandwich_holiday_absents("HR-EMP-00013", rows, self.holidays), 2)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_already_counting_still_adds_unmarked_days(self, _enabled, _sandwiched):
        # Stock counts the Absent Saturday itself; the unmarked Sunday is ours.
        rows = self.rows[:2] + [self.rows[3]]
        extra = count_sandwich_holiday_absents(
            "HR-EMP-00013", rows, self.holidays, already_counting_holiday_attendance=True
        )
        self.assertEqual(extra, 1)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_worked_or_leave_holidays_are_not_charged(self, _enabled, _sandwiched):
        rows = [
            _dict(attendance_date=date(2026, 7, 25), status="Present"),
            _dict(attendance_date=date(2026, 7, 26), status="On Leave"),
        ]
        self.assertEqual(count_sandwich_holiday_absents("HR-EMP-00013", rows, self.holidays), 0)

    @patch(
        "nepal_hrms.custom_code.attendance_holiday.covering_leave_application",
        return_value=_dict(name="LA"),
    )
    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_holiday_inside_a_leave_is_charged_by_the_leave(self, _enabled, _sandwiched, _leave):
        self.assertEqual(count_sandwich_holiday_absents("HR-EMP-00013", [], self.holidays), 0)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_worked_holiday_missing_from_stock_rows_is_not_charged(self, _enabled, _sandwiched):
        # Stock passes only Absent / Half Day / On Leave rows; the Present one is looked up.
        self.worked.return_value = [_dict(attendance_date=date(2026, 7, 25), status="Present")]
        self.assertEqual(count_sandwich_holiday_absents("HR-EMP-00013", [], self.holidays), 1)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=True)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_skips_days_outside_employment(self, _enabled, _sandwiched):
        # Relieved on the Saturday: Sunday belongs to the leaver count, not here.
        extra = count_sandwich_holiday_absents(
            "HR-EMP-00013", [], self.holidays, relieving_date=date(2026, 7, 25)
        )
        self.assertEqual(extra, 1)
        extra = count_sandwich_holiday_absents(
            "HR-EMP-00013", [], self.holidays, joining_date=date(2026, 7, 27)
        )
        self.assertEqual(extra, 0)

    @patch("nepal_hrms.custom_code.attendance_holiday.is_sandwiched", return_value=False)
    @patch("nepal_hrms.custom_code.attendance_holiday.sandwich_rule_enabled", return_value=True)
    def test_ignores_holiday_absent_that_is_not_sandwiched(self, _enabled, _sandwiched):
        extra = count_sandwich_holiday_absents("HR-EMP-00013", self.rows, self.holidays)
        self.assertEqual(extra, 0)
