from datetime import datetime
from unittest import TestCase
from unittest.mock import patch

from frappe import _dict

from nepal_hrms.overrides.attendance_override import compute_hours_from_checkin_rows


class TestHoursFromCheckinRows(TestCase):
	def test_normal_plus_approved_ooo_counts_both_pairs(self):
		rows = [
			_dict(
				time=datetime(2026, 8, 24, 9, 29, 16),
				log_type="IN",
				shift="F - 10:00-17:30",
				custom_attendance_type="Normal",
				custom_is_approved=0,
				custom_ooo_rejected=0,
			),
			_dict(
				time=datetime(2026, 8, 24, 16, 4, 31),
				log_type="OUT",
				shift="F - 10:00-17:30",
				custom_attendance_type="Normal",
				custom_is_approved=0,
				custom_ooo_rejected=0,
			),
			_dict(
				time=datetime(2026, 8, 24, 16, 5, 4),
				log_type="IN",
				shift="F - 10:00-17:30",
				custom_attendance_type="OOO Work",
				custom_is_approved=1,
				custom_ooo_rejected=0,
			),
			_dict(
				time=datetime(2026, 8, 24, 17, 51, 43),
				log_type="OUT",
				shift="F - 10:00-17:30",
				custom_attendance_type="OOO Work",
				custom_is_approved=1,
				custom_ooo_rejected=0,
			),
		]

		with patch(
			"nepal_hrms.overrides.attendance_override._status_from_hours",
			return_value="Present",
		) as status_from_hours:
			computed = compute_hours_from_checkin_rows(rows, shift_name="F - 10:00-17:30")

		status_from_hours.assert_called_once()
		self.assertEqual(computed.total_hours, 8.37)
		self.assertEqual(computed.first_in, datetime(2026, 8, 24, 9, 29, 16))
		self.assertEqual(computed.last_out, datetime(2026, 8, 24, 17, 51, 43))
		self.assertTrue(computed.has_normal)
		self.assertTrue(computed.has_ooo)
		self.assertFalse(computed.has_unapproved_ooo)
		self.assertEqual(computed.status, "Present")

	def test_unapproved_ooo_is_excluded(self):
		rows = [
			_dict(
				time=datetime(2026, 8, 24, 9, 29, 16),
				log_type="IN",
				custom_attendance_type="Normal",
				custom_is_approved=0,
			),
			_dict(
				time=datetime(2026, 8, 24, 16, 4, 31),
				log_type="OUT",
				custom_attendance_type="Normal",
				custom_is_approved=0,
			),
			_dict(
				time=datetime(2026, 8, 24, 16, 5, 4),
				log_type="IN",
				custom_attendance_type="OOO Work",
				custom_is_approved=0,
				custom_ooo_rejected=0,
			),
			_dict(
				time=datetime(2026, 8, 24, 17, 51, 43),
				log_type="OUT",
				custom_attendance_type="OOO Work",
				custom_is_approved=0,
				custom_ooo_rejected=0,
			),
		]

		with patch(
			"nepal_hrms.overrides.attendance_override._status_from_hours",
			return_value="Half Day",
		):
			computed = compute_hours_from_checkin_rows(rows)

		self.assertEqual(computed.total_hours, 6.59)
		self.assertEqual(computed.last_out, datetime(2026, 8, 24, 16, 4, 31))
		self.assertTrue(computed.has_unapproved_ooo)


class TestDayRebuildPenaltyMark(TestCase):
	"""An approved OOO that lifts a late day to Present must take its ½P away."""

	def test_cleared_penalty_mark_is_written_and_period_resynced(self):
		from unittest.mock import MagicMock

		from nepal_hrms.overrides import attendance_override as ao

		attendance = _dict(
			name="ATT-1",
			status="Half Day",
			working_hours=6.15,
			late_entry=1,
			early_exit=0,
			leave_type=None,
			half_day_status="Absent",
			custom_cnr_pool_penalty="half",
		)
		attendance.add_comment = MagicMock()
		computed = _dict(
			total_hours=7.81,
			status="Present",
			first_in=datetime(2026, 11, 4, 9, 21),
			last_out=datetime(2026, 11, 4, 17, 9),
			shift_name="Full Time 2",
			unpaired_in=False,
			ooo_hours=1.67,
			has_ooo=True,
			has_unapproved_ooo=False,
			checkin_names=[],
		)

		def clear_late(doc, *args, **kwargs):
			doc.late_entry = 0
			doc.custom_cnr_pool_penalty = ""

		meta = MagicMock()
		meta.has_field.return_value = True
		db = MagicMock()
		with patch.object(ao, "get_attendance_for_employee_date", return_value="ATT-1"), patch.object(
			ao.frappe, "get_doc", return_value=attendance
		), patch.object(ao, "compute_day_hours_from_checkins", return_value=computed), patch.object(
			ao, "_has_approved_attendance_request", return_value=False
		), patch.object(ao, "apply_late_early_to_attendance", side_effect=clear_late), patch.object(
			ao.frappe, "get_meta", return_value=meta
		), patch.object(ao.frappe, "db", db), patch.object(
			ao, "sync_month_pool_penalties"
		) as sync_period:
			ao.sync_attendance_hours_from_checkins("EMP-1", "2026-11-04")

		written = db.set_value.call_args_list[0].args[2]
		self.assertEqual(written["status"], "Present")
		self.assertEqual(written["custom_cnr_pool_penalty"], "")
		self.assertIsNone(written["half_day_status"])
		sync_period.assert_called_once_with("EMP-1", ao.getdate("2026-11-04"), current_name="ATT-1")
