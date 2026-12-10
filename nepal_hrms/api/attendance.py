import frappe
from nepal_compliance.nepali_date_utils.nepali_date import ad_to_bs

@frappe.whitelist()
def get_calendar_data():
    """
    Returns the current Nepali (BS) year, month, and day based on today's AD date.
    Used for setting default filters in BS-based reports.
    """
    today = frappe.utils.today()
    bs_date = ad_to_bs(today)
    
    return {
        "current_bs_year": bs_date.get("year"),
        "current_bs_month": bs_date.get("month"),
        "current_bs_day": bs_date.get("day")
    }


@frappe.whitelist()
def get_attendance_request_shifts(from_date, to_date=None, include_holidays=0):
    """The shifts the session employee may put on an Attendance Request for these dates.

    The PWA form offered every Shift Type, so people picked a shift that is not
    theirs: HRMS 16 then refuses the request ("Shift ... is not assigned"), and
    HRMS 15 accepts it and marks attendance under the wrong shift. Answered by
    HRMS's own Attendance Request code, so the form agrees with its validation.

    Returns {"shifts": [...], "suggested": shift or None}. An empty list means
    the employee has no shift to check against and any shift is accepted.
    """
    from frappe.utils import cint, getdate

    employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
    if not employee or not from_date:
        return {"shifts": [], "suggested": None}
    from_d = getdate(from_date)
    to_d = getdate(to_date or from_date)
    if to_d < from_d:
        from_d, to_d = to_d, from_d

    doc = frappe.new_doc("Attendance Request")
    doc.update(
        {
            "employee": employee,
            "from_date": from_d,
            "to_date": to_d,
            "include_holidays": cint(include_holidays),
        }
    )

    if hasattr(doc, "get_shifts_by_date"):
        # HRMS 16: the default shift and every shift assigned in the period are
        # allowed; the suggestion is the one shift that applies on every date.
        shifts_by_date, allowed = doc.get_shifts_by_date()
        active = doc.get_active_shifts(shifts_by_date)
    else:
        # HRMS 15 checks nothing, but only auto-fills an assignment covering the
        # whole range; offer what HRMS 16 would allow, so the shift is right.
        active = doc.get_active_shifts()
        if not active:
            # HRMS 15 skips open-ended assignments (no end date), the usual kind.
            active = sorted(
                set(
                    frappe.get_all(
                        "Shift Assignment",
                        filters={
                            "docstatus": 1,
                            "employee": employee,
                            "status": "Active",
                            "start_date": ("<=", from_d),
                        },
                        or_filters=[["end_date", ">=", to_d], ["end_date", "is", "not set"]],
                        pluck="shift_type",
                    )
                )
            )
        allowed = set(
            frappe.get_all(
                "Shift Assignment",
                filters={"docstatus": 1, "employee": employee, "start_date": ("<=", to_d)},
                or_filters=[["end_date", ">=", from_d], ["end_date", "is", "not set"]],
                pluck="shift_type",
            )
        )
        default_shift = frappe.db.get_value("Employee", employee, "default_shift")
        if default_shift:
            allowed.add(default_shift)

    allowed = sorted(s for s in allowed if s)
    suggested = active[0] if len(active) == 1 else (allowed[0] if len(allowed) == 1 else None)
    return {"shifts": allowed, "suggested": suggested}
