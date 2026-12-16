import copy
from contextlib import contextmanager

import frappe, traceback
from frappe import _
from hrms.payroll.doctype.salary_slip.salary_slip import SalarySlip, get_salary_component_data
from hrms.payroll.doctype.salary_slip.salary_slip import make_loan_repayment_entry
from hrms.payroll.doctype.salary_structure_assignment.salary_structure_assignment import (
    SALARY_COMPONENT_FLAGS,
)
from hrms.payroll.utils import COMPONENT_PARENTFIELDS, sanitize_expression
from frappe.utils import cint, flt, formatdate, getdate, add_days
from typing import Optional
from frappe.model.document import Document


DEFAULT_BASIC_BASE = "Basic Remuneration (SSF/PF Base)"
GROSS_BASE = "Total Fixed Remuneration (Gross)"
# The Salary Structure Assignment's own Base field. Deliberately distinct from
# GROSS_BASE: the slip's Gross Pay carries the Employer's SSF / PF / Gratuity
# earning on top of contractual salary, and nothing that is added to gross only
# to be deducted back should widen an attendance deduction.
ASSIGNMENT_BASE = "Assignment Base (Total Salary)"


def _get_attendance_deduction_base(
    selection,
    basic_salary,
    dearness_allowance,
    grade,
    basic_remuneration,
    total_fixed,
    assignment_base=0.0,
):
    """Resolve a human-readable settings choice to a monthly deduction base."""
    amounts = {
        "Basic Salary Only": basic_salary,
        "Basic Salary + Grade": basic_salary + grade,
        "Basic Salary + Dearness Allowance": basic_salary + dearness_allowance,
        "Basic Salary + Grade + Dearness Allowance": (
            basic_salary + grade + dearness_allowance
        ),
        DEFAULT_BASIC_BASE: basic_remuneration,
        GROSS_BASE: total_fixed,
        ASSIGNMENT_BASE: flt(assignment_base) or total_fixed,
    }
    return flt(amounts.get(selection, basic_remuneration))


def _deduction_base_lines(selection, ctx):
    """The component lines behind a resolved deduction base.

    Mirrors `_get_attendance_deduction_base` so the ? popover on each rate can
    name the salary components that were added up, not just the total. Returns
    [(label, amount), ...]; the caller reconciles the sum against the resolved
    base before showing it.
    """
    basic = ("Basic Salary", ctx.get("basic_salary"))
    grade = ("Grade", ctx.get("grade"))
    da = ("Dearness Allowance", ctx.get("dearness_allowance"))

    lines = {
        "Basic Salary Only": [basic],
        "Basic Salary + Grade": [basic, grade],
        "Basic Salary + Dearness Allowance": [basic, da],
        "Basic Salary + Grade + Dearness Allowance": [basic, grade, da],
        DEFAULT_BASIC_BASE: ctx.get("ssf_lines") or [],
        GROSS_BASE: ctx.get("gross_lines") or [],
        ASSIGNMENT_BASE: ctx.get("gross_lines") or [],
    }
    return lines.get(selection, ctx.get("ssf_lines") or [])


def _explain_rate(selection, lines, base_amount, divisor, divisor_basis, rate, multiplier=1.0, notes=None):
    """Payload the client turns into the dynamic ? popover for one daily rate.

    A breakdown that does not add up to the resolved base is collapsed to a
    single line: a popover that shows arithmetic failing is worse than one that
    shows only the total.
    """
    # A zero component is noise in the popover, and dropping it cannot change
    # the total the breakdown is reconciled against.
    lines = [(label, flt(amount)) for label, amount in (lines or []) if label and flt(amount)]
    total = flt(sum(amount for _label, amount in lines), 2)
    if not lines or abs(total - flt(base_amount, 2)) > 0.01:
        lines = [(selection, flt(base_amount))]

    return {
        "base_name": selection,
        "components": [{"label": label, "amount": flt(amount, 2)} for label, amount in lines],
        "base_amount": flt(base_amount, 2),
        "divisor": flt(divisor),
        "divisor_basis": divisor_basis,
        "multiplier": flt(multiplier),
        "rate": flt(rate, 2),
        "notes": [n for n in (notes or []) if n],
    }


def get_pool_penalty_days(employee, start_date, end_date):
    """Pool ½P / 1P days in this period, with the dates that produced them.

    ½P and 1P are written onto Attendance itself (Half Day / Absent), so HRMS
    counts them inside `absent_days`. Payroll needs them separated out to charge
    them on their own base, so read the marks back off Attendance -- it is the
    record of record, and policy escapes were already applied when the mark was
    assigned.

    A ½P is worth whatever Payroll Settings pays for a half day, because that is
    exactly what HRMS added to `absent_days` for the same Attendance row -- using a
    flat 0.5 here would leave a residue on a site configured otherwise.

    Returns (days, dates) where dates is [{date, kind, units}, ...].
    """
    if not frappe.get_meta("Attendance").has_field("custom_cnr_pool_penalty"):
        return 0.0, []

    half_day_units = (
        flt(frappe.db.get_single_value("Payroll Settings", "daily_wages_fraction_for_half_day"))
        or 0.5
    )

    rows = frappe.get_all(
        "Attendance",
        filters={
            "employee": employee,
            "attendance_date": ["between", [start_date, end_date]],
            "docstatus": 1,
        },
        fields=["attendance_date", "status", "half_day_status", "custom_cnr_pool_penalty"],
        order_by="attendance_date asc",
    )

    # The mark is only written when someone runs Recheck Attendance. The Monthly
    # Attendance Sheet BS does not wait for that -- it assigns the occurrence pool
    # live -- so a slip reading marks alone charged nothing while the sheet showed
    # the penalty. Assign it the same way here and let a stored mark override.
    from nepal_hrms.custom_code.attendance_policy import (
        assign_employee_pool_penalties_for_range,
        get_hr_settings,
    )

    try:
        assigned = assign_employee_pool_penalties_for_range(
            employee, start_date, end_date, get_hr_settings()
        )
    except Exception:
        assigned = {}

    # A holiday never earns a penalty. Date-based, not a status filter on the
    # query: a worked holiday carries status "Present".
    from nepal_hrms.custom_code.attendance_holiday import holiday_dates_between

    holiday_dates = holiday_dates_between(employee, start_date, end_date)
    # Nor does a day under a late/early escape -- even one whose stored mark
    # predates the escape because nobody has rechecked attendance since.
    from nepal_hrms.custom_code.policy_escape import escaped_dates

    escaped = escaped_dates(employee, "escape_late_early", start_date, end_date)

    days = 0.0
    dates = []
    for row in rows:
        day = getdate(row.attendance_date)
        if day in holiday_dates or day in escaped:
            continue
        kind = (row.custom_cnr_pool_penalty or "").strip() or (
            assigned.get(day) or ""
        )
        if kind not in ("half", "full"):
            continue
        units = 1.0 if kind == "full" else half_day_units
        days += units
        dates.append(
            {
                "date": str(row.attendance_date),
                "kind": kind,
                "units": units,
                # Whether HRMS already counted this day inside absent_days. A live
                # assignment on a row still reading Present is not in that bucket,
                # so subtracting it would invent absence that is not there.
                "in_absent_bucket": _counted_in_absent_bucket(row),
            }
        )
    return flt(days), dates


def _counted_in_absent_bucket(row):
    """True when HRMS's absent_days already contains this day."""
    status = (row.get("status") or "").strip()
    if status == "Absent":
        return True
    return status == "Half Day" and (row.get("half_day_status") or "").strip() == "Absent"


def _has_half_day_leave(employee, attendance_date):
    """True if this date is the half day of an approved half-day leave.

    Matches on half_day_date: the other days of a multi-day half-day leave are
    whole leave days, and this used to count them as half days too.
    """
    from nepal_hrms.custom_code.half_day import half_day_leave_on

    return bool(half_day_leave_on(employee, attendance_date))


def _get_paid_leave_days(employee, start_date, end_date):
    """Approved non-LWP leave days inside this payroll period."""
    from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days

    leaves = frappe.get_all(
        "Leave Application",
        filters={
            "employee": employee,
            "docstatus": 1,
            "status": "Approved",
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["leave_type", "from_date", "to_date", "half_day", "half_day_date"],
    )
    paid_days = 0.0
    for leave in leaves:
        if cint(frappe.db.get_value("Leave Type", leave.leave_type, "is_lwp")):
            continue
        clipped_from = max(getdate(leave.from_date), getdate(start_date))
        clipped_to = min(getdate(leave.to_date), getdate(end_date))
        half_day_date = (
            leave.half_day_date
            if leave.half_day_date
            and clipped_from <= getdate(leave.half_day_date) <= clipped_to
            else None
        )
        paid_days += get_number_of_leave_days(
            employee,
            leave.leave_type,
            clipped_from,
            clipped_to,
            half_day=1 if half_day_date else 0,
            half_day_date=half_day_date,
        )
    return flt(paid_days)



def count_sandwich_holiday_absents(
    employee,
    attendance_rows,
    holidays,
    already_counting_holiday_attendance=False,
    joining_date=None,
    relieving_date=None,
):
    """Sandwiched holidays the slip has not charged yet.

    Stock HRMS skips Absent on holidays unless Payroll Settings "Consider Marked
    Attendance on Holidays" is on, and nobody punches on a weekend they skipped,
    so usually there is no Attendance row for it at all. Counting only holiday
    rows marked Absent left an unmarked Saturday-Sunday between two absences
    paid, while the Monthly Attendance Sheet BS showed both as absent. Every
    holiday the sandwich rule catches is counted off the calendar instead,
    unless the day is already paid for another way:

    - worked (Present / Half Day / WFH) or covered by leave: the leave charges
      it, to salary for LWP and to the balance otherwise;
    - already Absent while stock counts holiday attendance itself;
    - before joining or after relieving: days_outside_employment() owns those.

    Off with Nepal HRMS Settings' sandwich rule, and for an employee with a
    sandwich escape (is_sandwiched checks both).
    """
    if not employee:
        return 0.0

    from nepal_hrms.custom_code.attendance_holiday import (
        covering_leave_application,
        is_sandwiched,
        sandwich_rule_enabled,
    )

    if not sandwich_rule_enabled():
        return 0.0

    joining = getdate(joining_date) if joining_date else None
    relieving = getdate(relieving_date) if relieving_date else None
    holiday_days = sorted({getdate(h) for h in (holidays or [])})

    status_by_day = {}
    for row in attendance_rows or []:
        day = getdate(row.get("attendance_date") if isinstance(row, dict) else row.attendance_date)
        status = row.get("status") if isinstance(row, dict) else row.status
        status_by_day[day] = (status or "").strip()
    # Stock's attendance list holds only Absent / Half Day / On Leave, so a worked
    # holiday would read as unmarked: look up the holidays' own rows.
    if holiday_days:
        for row in frappe.get_all(
            "Attendance",
            filters={
                "employee": employee,
                "docstatus": 1,
                "attendance_date": ["in", holiday_days],
                "status": ["in", ["Present", "Work From Home", "Half Day"]],
            },
            fields=["attendance_date", "status"],
        ):
            status_by_day[getdate(row.attendance_date)] = row.status

    extra = 0.0
    for day in holiday_days:
        if (joining and day < joining) or (relieving and day > relieving):
            continue
        status = status_by_day.get(day, "")
        if status in ("Present", "Work From Home", "Half Day", "On Leave"):
            continue
        if status == "Absent" and already_counting_holiday_attendance:
            continue
        if covering_leave_application(employee, day):
            continue
        if is_sandwiched(employee, day):
            extra += 1
    return extra


def period_leave_days_for_gross_rule(lwp_days, absent_days):
    """LWP + absent days in the payroll period that can trip LWP onto Gross."""
    return flt(lwp_days) + flt(absent_days)


def longest_lwp_streak(dates):
    """Longest run of consecutive dates in the set. 0 when empty."""
    ordered = sorted(getdate(day) for day in dates or [])
    if not ordered:
        return 0
    longest = run = 1
    for previous, current in zip(ordered, ordered[1:]):
        run = run + 1 if (current - previous).days == 1 else 1
        if run > longest:
            longest = run
    return longest


def lwp_days_in_qualifying_streaks(dates, threshold, start_date, end_date):
    """Days inside runs at least `threshold` long, counted within the period only.

    Only the unbroken stretch earns the gross rate. Unpaid days scattered
    elsewhere in the month are ordinary LWP and stay on the configured base.
    """
    threshold = cint(threshold)
    ordered = sorted(getdate(day) for day in dates or [])
    if not ordered or threshold <= 0:
        return 0
    start = getdate(start_date)
    end = getdate(end_date)

    qualifying = 0
    run = [ordered[0]]
    for previous, current in zip(ordered, ordered[1:]):
        if (current - previous).days == 1:
            run.append(current)
            continue
        if len(run) >= threshold:
            qualifying += sum(1 for day in run if start <= day <= end)
        run = [current]
    if len(run) >= threshold:
        qualifying += sum(1 for day in run if start <= day <= end)
    return qualifying


def lwp_should_use_gross(
    *,
    enable_continuous,
    max_continuous_lwp,
    continuous_threshold,
    enable_period_leave,
    period_leave_days,
    period_threshold,
    escape_lwp_gross,
):
    """Return (use_gross, is_continuous, is_period_leave).

    Continuous LWP: one application length is at least the threshold.
    Period leave: LWP + absent days in this payroll period is more than the threshold.
    """
    if cint(escape_lwp_gross):
        return False, 0, 0
    is_continuous = int(
        cint(enable_continuous)
        and flt(max_continuous_lwp) >= cint(continuous_threshold or 0)
    )
    is_period = int(
        cint(enable_period_leave) and flt(period_leave_days) > cint(period_threshold or 0)
    )
    return bool(is_continuous or is_period), is_continuous, is_period


ATTENDANCE_DEDUCTION_COMPONENTS = (
    "Leave and Late Deduction",
    "Leaves and Late Comings",
)
BASIC_EARNING_COMPONENTS = ("Basic Salary",)
DA_EARNING_COMPONENTS = ("Dearness Allowance",)
GRADE_EARNING_COMPONENTS = ("Grade", "Grade Amount", "Employee Grade Amount")
OTHER_ALLOWANCE_COMPONENTS = (
    "Other Allowance",
    "Miscellaneous Allowance",
    "Blog Allowance",
)
EMPLOYER_CONTRIBUTION_EARNINGS = (
    "Employer's Contribution SSF",
    "Provident Fund Employer",
    "Gratuity",
)
CONTRIBUTION_DEDUCTIONS = (
    "Employee's Contribution SSF",
    "Employer's Contribution SSF Deduction",
    "Provident Fund Employee",
    "Provident Fund Employer Deduction",
    "Gratuity Deduction",
)
# The three SSF rows. The offsetting deduction is named outright: _matches_component
# matches a root or "root - <variant>", never "root Deduction".
SSF_CONTRIBUTIONS = (
    "Employer's Contribution SSF",
    "Employee's Contribution SSF",
    "Employer's Contribution SSF Deduction",
)


def _matches_component(name, roots):
    name = (name or "").strip()
    return any(name == root or name.startswith(f"{root} - ") for root in roots)


TAKEN_FROM_EARNINGS_FIELD = "custom_taken_from_earnings"
AMOUNT_FROM_ASSIGNMENT_FIELD = "custom_amount_from_assignment"
SKIP_TAX_PROJECTION_FIELD = "custom_skip_tax_projection"


def _component_flag(component, fieldname):
    """A Salary Component checkbox, or None where the field or component is missing.

    Read from the component, not the slip or structure row: structures keep
    their own copy of the stock flags, and these must not go stale with them.
    """
    if not component or not frappe.get_meta("Salary Component").has_field(fieldname):
        return None
    value = frappe.get_cached_value("Salary Component", component, fieldname)
    # A component with no record answers nothing, rather than "unticked".
    return None if value is None else cint(value)


def _taken_from_earnings(component):
    """Whether this deduction's amount comes out of earnings rather than net pay.

    Until the checkbox exists on a site the attendance deduction keeps the
    behaviour it always had, so nothing changes before the field is synced.
    """
    flag = _component_flag(component, TAKEN_FROM_EARNINGS_FIELD)
    if flag is None:
        return _matches_component(component, ATTENDANCE_DEDUCTION_COMPONENTS)
    return bool(flag)


def _amount_from_assignment(component):
    """Whether the component's amount is typed per employee in the SSA table."""
    return bool(_component_flag(component, AMOUNT_FROM_ASSIGNMENT_FIELD))


def _is_attendance_deduction(component):
    """The leave/late row the earned-salary pass takes out of earnings."""
    return _matches_component(
        component, ATTENDANCE_DEDUCTION_COMPONENTS
    ) and _taken_from_earnings(component)


def _skips_tax_projection(component):
    """Leave this deduction out of the future months tax projects.

    A deduction already taken from earnings is not an exemption at all, and one
    that varies by month cannot be repeated for the rest of the year: repeating
    one month's leave/late penalty is what cut taxable income by ~11x it.
    """
    return _taken_from_earnings(component) or bool(
        _component_flag(component, SKIP_TAX_PROJECTION_FIELD)
    )


def validate_payroll_entry_period(doc):
    """A draft slip linked to a Payroll Entry must sit inside that entry's period.

    A slip opened from the entry's Connections tab arrived with dates guessed
    from the employee's last slip or today, so a Mangsir entry could hold a
    Poush slip: attendance, divisor and tax then all ran for the wrong month,
    and nothing in HRMS checks it.
    """
    if not doc.payroll_entry or cint(doc.docstatus) != 0:
        return
    period = frappe.db.get_value(
        "Payroll Entry", doc.payroll_entry, ["start_date", "end_date"], as_dict=True
    )
    if not period or not (period.start_date and period.end_date):
        return
    if not (doc.start_date and doc.end_date):
        doc.start_date, doc.end_date = period.start_date, period.end_date
        return
    if getdate(doc.start_date) < getdate(period.start_date) or getdate(doc.end_date) > getdate(
        period.end_date
    ):
        frappe.throw(
            _(
                "This Salary Slip runs {0} to {1}, but Payroll Entry {2} is for {3} to {4}. "
                "Set the slip's dates to the Payroll Entry's period, or remove the Payroll Entry link."
            ).format(
                frappe.bold(formatdate(doc.start_date)),
                frappe.bold(formatdate(doc.end_date)),
                frappe.bold(doc.payroll_entry),
                formatdate(period.start_date),
                formatdate(period.end_date),
            ),
            title=_("Dates Outside the Payroll Entry"),
        )


ONE_OFF_EARNING_ROOTS = ("Overtime", "Earning Adjustment")


def _earning_skips_tax_projection(component):
    """Count this earning only in the months it is paid, never in the forecast.

    Stock HRMS forecasts the year by repeating every structure earning for each
    remaining month; only Additional Salary is treated as one-off. A month of
    overtime then entered the annual taxable income once per remaining month.
    Until the checkbox exists on a site, the overtime and adjustment rows
    nepal_hrms creates are treated as ticked.
    """
    flag = _component_flag(component, SKIP_TAX_PROJECTION_FIELD)
    if flag is None:
        return _matches_component(component, ONE_OFF_EARNING_ROOTS)
    return bool(flag)


def one_off_taxable_earnings(earnings):
    """This month's full-period taxable amount of the earnings not to forecast.

    Mirrors stock get_taxable_earnings(based_on_payment_days=0), which is what
    the forecast multiplies; Additional Salary amounts are already one-off there.
    """
    total = 0.0
    for row in earnings or []:
        if not cint(row.get("is_tax_applicable")):
            continue
        if not _earning_skips_tax_projection(row.get("salary_component")):
            continue
        additional = flt(row.get("additional_amount"))
        amount = flt(row.get("amount")) if additional else flt(row.get("default_amount"))
        total += amount - additional
    return total


def _unevaluated_row(struct_row):
    """A Salary Structure row in the shape HRMS 16 hands to the salary slip.

    Same keys as SalaryStructureAssignment._evaluate_component_table, with no
    full-cycle amount worked out: condition_met = False tells the slip to
    evaluate default_amount itself. A fresh dict, never the cached structure row.
    """
    row = frappe._dict(
        default_amount=0,
        amount=flt(struct_row.amount),
        condition_met=False,
        condition=sanitize_expression(struct_row.condition),
        formula=sanitize_expression(struct_row.formula),
        precision=struct_row.precision("amount"),
    )
    for field in SALARY_COMPONENT_FLAGS:
        row[field] = struct_row.get(field)
    return row


def _show_only(row):
    """Keep a deduction row on the slip without it counting anywhere."""
    row.do_not_include_in_total = 1
    row.do_not_include_in_accounts = 1
    row.exempted_from_income_tax = 0


def _check_setting(settings, fieldname, default=0):
    value = settings.get(fieldname)
    return cint(default if value is None else value)


GRADE_ORDER_FIELD = "attendance_deduction_grade_order"
GRADE_ORDER_TABLE = "Nepal HRMS Company Grade Order"
GRADE_PRO_RATA = "Basic and Grade pro rata"
GRADE_LAST = "Basic first, then Grade"


def grade_taken_last(company, settings):
    """The company's Basic and Grade order from Nepal HRMS Settings, else the site's.

    A site whose settings predate the option has neither, and keeps pro rata.
    """
    order = None
    if company and frappe.db.table_exists(GRADE_ORDER_TABLE):
        order = frappe.db.get_value(
            GRADE_ORDER_TABLE,
            {"parent": "Nepal HRMS Settings", "parentfield": "company_grade_orders", "company": company},
            "grade_order",
        )
    return (order or settings.get(GRADE_ORDER_FIELD) or GRADE_PRO_RATA) == GRADE_LAST


def allocate_attendance_deduction(components, deduction_amount, proportional=False, grade_last=False):
    """Allocate a deduction without making any earned component negative.

    ``components`` is a list of dictionaries containing a unique ``key``, a
    fixed ``amount`` and whether the component ``contributes`` to the
    SSF/PF/Gratuity base.

    Allowances-first mode consumes non-contribution earnings first, then spills
    into the contribution base. With ``grade_last`` Grade (``grade``) is kept
    out of both and taken only once Basic is used up, instead of pro rata with
    it. Proportional mode treats every fixed component as one pool.
    """
    normalized = [
        {
            "key": component["key"],
            "amount": max(flt(component.get("amount")), 0.0),
            "contributes": bool(component.get("contributes")),
            "grade": bool(component.get("grade")),
        }
        for component in components
    ]
    earned = {component["key"]: component["amount"] for component in normalized}
    requested = max(flt(deduction_amount, 2), 0.0)
    remaining = requested

    def consume(group):
        nonlocal remaining
        group = [component for component in group if earned[component["key"]] > 0]
        amounts_in_cents = {
            component["key"]: int(round(earned[component["key"]] * 100))
            for component in group
        }
        available_in_cents = sum(amounts_in_cents.values())
        target_in_cents = min(int(round(remaining * 100)), available_in_cents)
        if not group or target_in_cents <= 0:
            return

        shares = {}
        remainders = []
        allocated_in_cents = 0
        for component in group:
            key = component["key"]
            numerator = target_in_cents * amounts_in_cents[key]
            share, remainder = divmod(numerator, available_in_cents)
            shares[key] = share
            allocated_in_cents += share
            remainders.append((remainder, key))

        for _remainder, key in sorted(
            remainders, key=lambda item: item[0], reverse=True
        )[
            : target_in_cents - allocated_in_cents
        ]:
            shares[key] += 1

        for component in group:
            key = component["key"]
            earned[key] = flt((amounts_in_cents[key] - shares[key]) / 100, 2)
        remaining = flt(remaining - target_in_cents / 100, 2)

    if proportional:
        consume(normalized)
    else:
        held = [c for c in normalized if grade_last and c["grade"]]
        others = [c for c in normalized if c not in held]
        consume([c for c in others if not c["contributes"]])
        consume([c for c in others if c["contributes"]])
        consume(held)

    fixed_contribution_base = flt(
        sum(component["amount"] for component in normalized if component["contributes"]),
        2,
    )
    earned_contribution_base = flt(
        sum(earned[component["key"]] for component in normalized if component["contributes"]),
        2,
    )
    return {
        "earned_amounts": earned,
        "requested_deduction": requested,
        "applied_deduction": flt(requested - remaining, 2),
        "unapplied_deduction": remaining,
        "fixed_contribution_base": fixed_contribution_base,
        "earned_contribution_base": earned_contribution_base,
    }


# Every name compute_nepal_hr_variables() puts into the formula context. Keep the
# two in step: a Salary Structure formula may use any of them, and HRMS 16 also
# evaluates those formulas on the Salary Structure Assignment, where there is no
# salary slip to compute them from (see neutral_nepal_hr_variables).
NEPAL_HR_NUMERIC_VARIABLES = (
    "late_entry_half_days",
    "early_exit_half_days",
    "out_of_office_half_days",
    "late_entry_full_days",
    "early_exit_full_days",
    "lwp_days",
    "unapproved_absent_days",
    "penalty_days",
    "total_absent_days",
    "lwp_deduction_rate",
    "unapproved_absent_rate",
    "penalty_deduction_rate",
    "late_deduction_rate",
    "gross_lwp_days",
    "normal_lwp_days",
    "gross_lwp_rate",
    "max_continuous_lwp_days",
    "is_continuous_lwp_gross",
    "is_period_leave_gross",
    "period_leave_days",
    "calculate_attendance_deductions_through_earned_salary",
    "proportionally_reduce_earnings_for_attendance_deductions",
    "leave_late_deduction_total",
)
NEPAL_HR_TEXT_VARIABLES = (
    "half_day_deduction_base",
    "lwp_deduction_base",
    "unapproved_absence_deduction_base",
    "penalty_deduction_base",
)


def neutral_nepal_hr_variables():
    """The formula variables for a full period with no leave, absence or penalty.

    Used where formulas are evaluated without a salary slip: the Salary Structure
    Assignment works out a full-cycle amount per component for its CTC and gross
    figures, and a name it cannot resolve stops the assignment from saving.
    """
    variables = dict.fromkeys(NEPAL_HR_NUMERIC_VARIABLES, 0.0)
    variables.update(dict.fromkeys(NEPAL_HR_TEXT_VARIABLES, ""))
    return variables


def compute_nepal_hr_variables(doc, data):
    if isinstance(doc, dict):
        doc = frappe._dict(doc)

    # C&R settings live on Nepal HRMS Settings. reassign_hr_module._copy_hr_settings()
    # migrated them off Nepal Compliance Settings, which no longer declares the fields
    # at all -- reading it there silently returned the hardcoded defaults for every one.
    try:
        from nepal_hrms.custom_code.attendance_policy import get_hr_settings

        settings = get_hr_settings()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Nepal HRMS settings unavailable for payroll")
        settings = frappe._dict()

    from nepal_hrms.custom_code.attendance_policy import get_approved_application

    late_entry_half_days = 0.0
    early_exit_half_days = 0.0
    out_of_office_half_days = 0.0
    late_entry_full_days = 0.0
    early_exit_full_days = 0.0

    from nepal_hrms.custom_code.payroll.bs_period import effective_start_date

    start_date = effective_start_date(doc)
    end_date = getdate(doc.end_date)
    employee = doc.employee

    from nepal_hrms.custom_code.policy_escape import (
        get_policy_escapes_for_period,
        has_policy_escape,
    )

    period_escapes = get_policy_escapes_for_period(employee, start_date, end_date)
    # Pay follows leave alone. get_working_days_details has already handed back
    # the payment days attendance took and zeroed the absent bucket, which is
    # what silences the unapproved-absence charge and keeps absent days out of
    # the period-leave gross threshold; the OOO half-days and the pool penalties
    # are counted here instead, so they are stopped here.
    escape_attendance = cint(period_escapes.escape_attendance_deduction)

    # 1. Late Entry & Early Exit
    # Nothing to count here any more: every C&R penalty -- pool ½P / 1P and major
    # delays alike -- is written onto Attendance as a penalty mark and charged once
    # through Penalty Days below, which is how the Monthly Attendance Sheet BS
    # reports it. These two stay at zero so the fields on the slip agree.

    # 2. Out of Office Overages
    # Personal Work OOO Application over max paid hours => half-day.
    # PWA OOO Work is Office Work: approved check-in hours do not create personal overage,
    # but Personal Work Application over limit still does. If Personal hours on Attendance
    # custom_ooo_hours exceed limit with a Personal Application, count once.
    max_paid_ooo = flt(getattr(settings, "max_paid_out_of_office_hours", 2.0) or 2.0)
    ooo_apps = frappe.get_all(
        "Out of Office Application",
        filters={
            "employee": employee,
            "attendance_date": ["between", [start_date, end_date]],
            "status": "Approved",
            "docstatus": 1,
        },
        fields=["attendance_date", "total_hours", "type_of_work"],
    )
    for ooo in ooo_apps:
        if escape_attendance or has_policy_escape(
            employee, "escape_applications", ooo.attendance_date
        ):
            continue
        if ooo.type_of_work != "Personal Work":
            continue
        from nepal_hrms.custom_code.half_day import scaled_max_paid_ooo_hours, scaling_enabled

        # Half-day leave: with scaling on, the worked half gets half the allowance
        # and is charged like any day; off, the leave excuses the day as before.
        half_leave = _has_half_day_leave(employee, ooo.attendance_date)
        allowance = scaled_max_paid_ooo_hours(max_paid_ooo, employee, ooo.attendance_date)
        if flt(ooo.total_hours) > allowance and (not half_leave or scaling_enabled()):
            out_of_office_half_days += 1.0

    # PWA OOO Work is Office Work: manager-approved check-ins do not add personal overage.
    # Personal Work must use Out of Office Application (handled above).

    # 3. Distinct LWP vs Unapproved Absent
    lwp_days = flt(doc.leave_without_pay or 0)
    # absent_days and leave_without_pay are disjoint in HRMS: `absent` is counted
    # from Attendance status=Absent, `lwp` from LWP leave types, and payment_days
    # subtracts both (see hrms salary_slip.py get_working_days_details). Deducting
    # lwp_days here under-counted unapproved absence by exactly the LWP days, so
    # 3 absent + 2 LWP was charged as 1 + 2 = 3 days instead of 5.
    # absent_days is rewritten below to carry genuine absence only, so reading it
    # here would drop the penalties on every recompute. custom_total_unpaid_days is
    # the stable copy of HRMS's full bucket, snapshotted in get_working_days_details.
    total_absent_days = flt(_total_unpaid_days(doc))
    if total_absent_days < 0:
        total_absent_days = 0.0

    # ½P / 1P are Attendance rows too, so they are already inside absent_days.
    # Split them out so each is charged on its own configured base; never let the
    # split drive the genuine-absence count negative if the two disagree.
    penalty_days, penalty_dates = get_pool_penalty_days(employee, start_date, end_date)
    penalty_days = flt(penalty_days)
    if escape_attendance:
        # Cleared rather than left at rate 0: a breakdown listing penalty dates
        # next to a zero charge reads as a bug, not as an escape.
        penalty_days, penalty_dates = 0.0, []
    # Only the penalty days HRMS already folded into absent_days come back out of
    # it. A penalty assigned live, on a row still reading Present, was never in
    # that bucket -- clamping the whole figure against it used to zero the charge
    # entirely whenever Recheck Attendance had not been run.
    penalty_inside_bucket = min(
        flt(sum(flt(d.get("units")) for d in penalty_dates if d.get("in_absent_bucket"))),
        total_absent_days,
    )
    unapproved_absent_days = flt(total_absent_days - penalty_inside_bucket)
    if unapproved_absent_days < 0:
        unapproved_absent_days = 0.0

    # Absent and penalty are different things and are never shown as one number.
    # HRMS keeps a single bucket; the slip reports genuine absence in absent_days and
    # the penalties in Penalty Days, which is how the Monthly Attendance Sheet BS
    # reports them too. The full bucket stays on custom_total_unpaid_days.
    doc.absent_days = unapproved_absent_days

    # 4. LWP streak / period-leave count & Gross Salary Deduction Rate
    # Policy: normal LWP on the configured base; unapproved absence or either
    # Gross-LWP rule (continuous application, or too many LWP + absent days in the
    # payroll period) uses gross.
    is_continuous_lwp_gross = 0
    max_continuous_lwp = 0

    lwp_leaves = frappe.get_all(
        "Leave Application",
        filters={
            "employee": employee,
            "docstatus": 1,
            "status": "Approved",
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date],
        },
        fields=["from_date", "to_date", "leave_type"],
    )
    # The streak is the run of unpaid days the employee actually took, not the
    # length of any one Leave Application. Six consecutive days filed as four
    # applications is still six days away, and measuring each application alone
    # let a long absence dodge the continuous-LWP rule entirely.
    lwp_dates = set()
    for l in lwp_leaves:
        if not frappe.db.get_value("Leave Type", l.leave_type, "is_lwp"):
            continue
        day = getdate(l.from_date)
        last = getdate(l.to_date)
        while day <= last:
            lwp_dates.add(day)
            day = add_days(day, 1)

    max_continuous_lwp = longest_lwp_streak(lwp_dates)
    lwp_streak_dates = lwp_dates

    # Per-day rates come from the Salary Structure Assignment via `data`, which
    # carries every SSA field (SalarySlip selects "*"). They must NOT be read off
    # `doc`: Salary Slip has no `base` field and BaseDocument has no __getattr__,
    # so `doc.base` raises AttributeError. `doc.gross_pay` is also still 0 here --
    # this runs while the earnings table is being built.
    ssa_base = flt(data.get("base"))
    basic_remuneration = flt(data.get("custom_basic_remuneration"))
    total_fixed = flt(data.get("custom_total_fixed_remuneration")) or ssa_base

    if not basic_remuneration:
        # Assignment predating the Nepal breakdown: derive rather than divide by 0.
        percent = flt(settings.get("default_basic_percent") or 60)
        basic_remuneration = flt(ssa_base * percent / 100.0, 2)

    basic_salary = flt(data.get("custom_basic_salary")) or basic_remuneration
    dearness_allowance = flt(data.get("custom_dearness_allowance"))
    grade = flt(data.get("custom_grade_amount"))
    half_day_base_name = settings.get("half_day_deduction_base") or DEFAULT_BASIC_BASE
    lwp_base_name = settings.get("lwp_deduction_base") or DEFAULT_BASIC_BASE
    absent_base_name = settings.get("unapproved_absence_deduction_base") or GROSS_BASE
    # Unset falls back to the half-day base, which is what ½P / 1P were charged
    # on before they had a base of their own.
    penalty_base_name = settings.get("penalty_deduction_base") or half_day_base_name

    # Component lines behind the two composite bases, so each rate's ? popover
    # can name what was added up. The SSF line-up follows the same two toggles
    # compute_basic_remuneration() reads.
    ssf_lines = [("Basic Salary", basic_salary)]
    include_grade = settings.get("include_grade_in_ssf_base")
    if cint(1 if include_grade is None else include_grade):
        ssf_lines.append(("Grade", grade))
    if cint(settings.get("include_da_in_ssf_base") or 0):
        ssf_lines.append(("Dearness Allowance", dearness_allowance))

    gross_lines = [
        ("Basic Salary", basic_salary),
        ("Dearness Allowance", dearness_allowance),
        ("Grade", grade),
    ]
    try:
        from nepal_hrms.custom_code.payroll.salary_breakdown import get_allowance_rows

        assignment = getattr(doc, "_salary_structure_assignment", None) or {}
        for row in get_allowance_rows(assignment.get("name") or data.get("name")):
            if row.salary_component:
                gross_lines.append((row.salary_component, flt(row.amount)))
    except Exception:
        # The popover is explanatory only -- never let it break payroll.
        frappe.log_error(frappe.get_traceback(), "Nepal deduction base breakdown failed")
        gross_lines = []

    base_ctx = {
        "basic_salary": basic_salary,
        "dearness_allowance": dearness_allowance,
        "grade": grade,
        "ssf_lines": ssf_lines,
        "gross_lines": gross_lines,
    }

    def resolve_base(selection):
        return _get_attendance_deduction_base(
            selection,
            basic_salary,
            dearness_allowance,
            grade,
            basic_remuneration,
            total_fixed,
            assignment_base=ssa_base,
        )

    half_day_monthly_base = resolve_base(half_day_base_name)
    lwp_monthly_base = resolve_base(lwp_base_name)
    absent_monthly_base = resolve_base(absent_base_name)
    penalty_monthly_base = resolve_base(penalty_base_name)

    working_days, divisor_basis = slip_daily_divisor(doc)

    basic_daily = flt(basic_remuneration) / working_days if working_days else 0.0
    gross_daily = flt(total_fixed) / working_days if working_days else 0.0
    half_day_base_daily = flt(half_day_monthly_base) / working_days if working_days else 0.0
    configured_lwp_daily = flt(lwp_monthly_base) / working_days if working_days else 0.0
    configured_absent_daily = flt(absent_monthly_base) / working_days if working_days else 0.0
    configured_penalty_daily = flt(penalty_monthly_base) / working_days if working_days else 0.0

    paid_leave_days = _get_paid_leave_days(employee, start_date, end_date)
    # The threshold rule asks how much of the period was unpaid, so it keeps
    # counting ½P / 1P days even though they are deducted on their own base.
    period_leave_days = period_leave_days_for_gross_rule(lwp_days, total_absent_days)
    threshold_lwp = cint(getattr(settings, "continuous_lwp_threshold_days", 5) or 5)
    period_threshold = cint(getattr(settings, "period_leave_gross_lwp_threshold", 5) or 5)
    use_gross, is_continuous_lwp_gross, is_period_leave_gross = lwp_should_use_gross(
        enable_continuous=getattr(settings, "enable_continuous_lwp_gross_deduction", 0),
        max_continuous_lwp=max_continuous_lwp,
        continuous_threshold=threshold_lwp,
        enable_period_leave=getattr(settings, "enable_period_leave_gross_lwp", 0),
        period_leave_days=period_leave_days,
        period_threshold=period_threshold,
        escape_lwp_gross=period_escapes.escape_continuous_lwp_gross,
    )
    # Only the qualifying stretch is charged on gross; the rest stays on the
    # configured LWP base. A period-leave breach is a statement about the whole
    # period, so it does take every unpaid day with it.
    if is_period_leave_gross:
        gross_lwp_days = flt(lwp_days)
    elif is_continuous_lwp_gross:
        gross_lwp_days = min(
            flt(
                lwp_days_in_qualifying_streaks(
                    lwp_streak_dates, threshold_lwp, start_date, end_date
                )
            ),
            flt(lwp_days),
        )
    else:
        gross_lwp_days = 0.0
    normal_lwp_days = max(flt(lwp_days) - gross_lwp_days, 0.0)

    lwp_deduction_rate = configured_lwp_daily
    gross_lwp_rate = gross_daily if gross_lwp_days else 0.0

    # The escape only relaxes a configured gross absence rate.
    if cint(period_escapes.escape_absent_gross) and absent_base_name == GROSS_BASE:
        unapproved_absent_rate = basic_daily
    else:
        unapproved_absent_rate = configured_absent_daily
    # The absence escape relaxes a gross ½P / 1P rate the same way.
    if cint(period_escapes.escape_absent_gross) and penalty_base_name == GROSS_BASE:
        penalty_deduction_rate = basic_daily
    else:
        penalty_deduction_rate = configured_penalty_daily
    # Each late/early/OOO penalty count represents half a day.
    late_deduction_rate = half_day_base_daily * 0.5

    # Per-rate explanations for the ? popovers. Each one names the base it was
    # charged on, the components inside that base, and the divisor -- computed
    # here rather than in the client so the popover can never drift from the
    # arithmetic that actually produced the rate.
    def explain(selection, base_amount, rate, multiplier=1.0, notes=None):
        return _explain_rate(
            selection,
            _deduction_base_lines(selection, base_ctx),
            base_amount,
            working_days,
            divisor_basis,
            rate,
            multiplier=multiplier,
            notes=notes,
        )

    lwp_notes = []
    if gross_lwp_days and normal_lwp_days:
        lwp_notes.append(
            _(
                "{0} unpaid day(s) fall in a qualifying stretch and are charged on the gross base; the remaining {1} stay on {2}."
            ).format(flt(gross_lwp_days), flt(normal_lwp_days), lwp_base_name)
        )
    if use_gross and is_continuous_lwp_gross:
        lwp_notes.append(
            _("A single LWP application reached the continuous threshold of {0} days, so LWP is charged on Gross instead of the configured base.").format(threshold_lwp)
        )
    if use_gross and is_period_leave_gross:
        lwp_notes.append(
            _("LWP + absent days in this period ({0}) exceeded the Period Leave Threshold of {1}, so LWP is charged on Gross instead of the configured base.").format(flt(period_leave_days), period_threshold)
        )

    absent_notes = []
    absent_selection = absent_base_name
    if cint(period_escapes.escape_absent_gross) and absent_base_name == GROSS_BASE:
        absent_selection = DEFAULT_BASIC_BASE
        absent_notes.append(
            _("A policy escape relaxed the configured Gross base for this period, so unapproved absence is charged on Basic Remuneration.")
        )

    penalty_selection = penalty_base_name
    penalty_notes = []
    if cint(period_escapes.escape_absent_gross) and penalty_base_name == GROSS_BASE:
        penalty_selection = DEFAULT_BASIC_BASE
        penalty_notes.append(
            _("A policy escape relaxed the configured Gross base for this period, so ½P / 1P penalties are charged on Basic Remuneration.")
        )
    if not settings.get("penalty_deduction_base"):
        penalty_notes.append(
            _("Penalty Deduction Base is not set, so the Half-Day Deduction Base is used.")
        )

    if escape_attendance:
        escape_note = _(
            "A policy escape pays this employee on leave alone, so attendance charges nothing this period."
        )
        absent_notes.append(escape_note)
        penalty_notes.append(escape_note)

    rate_explanations = {
        "custom_late_deduction_rate": explain(
            half_day_base_name,
            half_day_monthly_base,
            late_deduction_rate,
            multiplier=0.5,
            notes=[_("Each late entry, early exit or out-of-office penalty counts as half a day, so the daily rate is halved.")],
        ),
        "custom_lwp_deduction_rate": explain(
            lwp_base_name, lwp_monthly_base, lwp_deduction_rate, notes=lwp_notes
        ),
        "custom_gross_lwp_rate": explain(
            GROSS_BASE, total_fixed, gross_lwp_rate, notes=lwp_notes
        ),
        "custom_unapproved_absent_rate": explain(
            absent_selection,
            basic_remuneration if absent_selection != absent_base_name else absent_monthly_base,
            unapproved_absent_rate,
            notes=absent_notes,
        ),
        "custom_penalty_deduction_rate": explain(
            penalty_selection,
            basic_remuneration if penalty_selection != penalty_base_name else penalty_monthly_base,
            penalty_deduction_rate,
            notes=penalty_notes,
        ),
    }

    ssf_base_explanation = _explain_rate(
        DEFAULT_BASIC_BASE,
        ssf_lines,
        basic_remuneration,
        0,
        divisor_basis,
        basic_remuneration,
        notes=[
            _("Contribution base for SSF, PF, gratuity, festival pay and overtime. Dearness Allowance and Other Allowances are included only when Nepal HRMS Settings says so."),
            _("A policy escape keeps SSF on this fixed base: leave, absence and penalties reduce earnings but not SSF.")
            if cint(period_escapes.get("escape_ssf_earned_scaling"))
            else "",
        ],
    )

    half_day_penalties = flt(
        late_entry_half_days + early_exit_half_days + out_of_office_half_days
    )
    half_day_deduction = flt(half_day_penalties * late_deduction_rate, 2)
    lwp_deduction_amount = flt(
        gross_lwp_days * gross_lwp_rate + normal_lwp_days * lwp_deduction_rate, 2
    )
    absent_deduction_amount = flt(unapproved_absent_days * unapproved_absent_rate, 2)
    penalty_deduction_amount = flt(penalty_days * penalty_deduction_rate, 2)
    leave_late_deduction_total = flt(
        half_day_deduction
        + lwp_deduction_amount
        + absent_deduction_amount
        + penalty_deduction_amount,
        2,
    )

    data["late_entry_half_days"] = late_entry_half_days
    data["early_exit_half_days"] = early_exit_half_days
    data["out_of_office_half_days"] = out_of_office_half_days
    data["late_entry_full_days"] = late_entry_full_days
    data["early_exit_full_days"] = early_exit_full_days
    data["lwp_days"] = lwp_days
    data["unapproved_absent_days"] = unapproved_absent_days
    data["penalty_days"] = penalty_days
    data["total_absent_days"] = total_absent_days
    data["lwp_deduction_rate"] = lwp_deduction_rate
    data["unapproved_absent_rate"] = unapproved_absent_rate
    data["penalty_deduction_rate"] = penalty_deduction_rate
    data["late_deduction_rate"] = late_deduction_rate
    data["gross_lwp_days"] = gross_lwp_days
    data["normal_lwp_days"] = normal_lwp_days
    data["gross_lwp_rate"] = gross_lwp_rate
    data["max_continuous_lwp_days"] = flt(max_continuous_lwp)
    data["is_continuous_lwp_gross"] = is_continuous_lwp_gross
    data["is_period_leave_gross"] = is_period_leave_gross
    data["period_leave_days"] = period_leave_days
    data["half_day_deduction_base"] = half_day_base_name
    data["lwp_deduction_base"] = lwp_base_name
    data["unapproved_absence_deduction_base"] = absent_base_name
    data["penalty_deduction_base"] = penalty_base_name
    earned_salary_mode = _check_setting(
        settings,
        "calculate_attendance_deductions_through_earned_salary",
        default=1,
    )
    proportional_earning_reduction = _check_setting(
        settings,
        "proportionally_reduce_earnings_for_attendance_deductions",
        default=0,
    )
    data["calculate_attendance_deductions_through_earned_salary"] = earned_salary_mode
    data["proportionally_reduce_earnings_for_attendance_deductions"] = (
        proportional_earning_reduction
    )
    data["leave_late_deduction_total"] = leave_late_deduction_total
    visible_values = {
        "custom_ssf_base": flt(basic_remuneration, 2),
        "custom_paid_leave_days": paid_leave_days,
        "custom_late_entry_half_days": late_entry_half_days,
        "custom_early_exit_half_days": early_exit_half_days,
        "custom_out_of_office_half_days": out_of_office_half_days,
        "custom_unapproved_absent_days": unapproved_absent_days,
        "custom_penalty_days": penalty_days,
        "custom_late_entry_full_days": late_entry_full_days,
        "custom_early_exit_full_days": early_exit_full_days,
        "custom_late_deduction_rate": flt(late_deduction_rate, 2),
        "custom_lwp_deduction_rate": flt(lwp_deduction_rate, 2),
        "custom_unapproved_absent_rate": flt(unapproved_absent_rate, 2),
        "custom_penalty_deduction_rate": flt(penalty_deduction_rate, 2),
        "custom_late_deduction_amount": half_day_deduction,
        "custom_lwp_deduction_amount": lwp_deduction_amount,
        "custom_unapproved_absent_deduction_amount": absent_deduction_amount,
        "custom_penalty_deduction_amount": penalty_deduction_amount,
        "custom_leave_late_deduction_total": leave_late_deduction_total,
        "custom_is_continuous_lwp_gross": is_continuous_lwp_gross,
        "custom_is_period_leave_gross": is_period_leave_gross,
        "custom_gross_lwp_days": gross_lwp_days,
        "custom_gross_lwp_rate": flt(gross_lwp_rate, 2),
        "custom_max_continuous_lwp_days": flt(max_continuous_lwp),
    }
    for fieldname, value in visible_values.items():
        if doc.meta.has_field(fieldname):
            doc.set(fieldname, value)
    if doc.meta.has_field("custom_attendance_breakdown_data"):
        doc.custom_attendance_breakdown_data = frappe.as_json(
            {
                **visible_values,
                "half_day_deduction_amount": half_day_deduction,
                "unapproved_absent_deduction_amount": absent_deduction_amount,
                "daily_divisor": flt(working_days),
                "daily_divisor_basis": divisor_basis,
                "half_day_deduction_base": half_day_base_name,
                "lwp_deduction_base": lwp_base_name,
                "unapproved_absence_deduction_base": absent_base_name,
                "penalty_deduction_base": penalty_base_name,
                "penalty_dates": penalty_dates,
                "total_absent_days": total_absent_days,
                "escape_attendance_deduction": escape_attendance,
                "escape_ssf_earned_scaling": cint(period_escapes.get("escape_ssf_earned_scaling")),
                "period_leave_days": period_leave_days,
                "is_period_leave_gross": is_period_leave_gross,
                "rate_explanations": rate_explanations,
                "ssf_base_explanation": ssf_base_explanation,
            }
        )
    doc._nepal_hr_vars = {
        "late_entry_half_days": late_entry_half_days,
        "early_exit_half_days": early_exit_half_days,
        "out_of_office_half_days": out_of_office_half_days,
        "late_entry_full_days": late_entry_full_days,
        "early_exit_full_days": early_exit_full_days,
        "lwp_days": lwp_days,
        "unapproved_absent_days": unapproved_absent_days,
        "penalty_days": penalty_days,
        "total_absent_days": total_absent_days,
        "lwp_deduction_rate": lwp_deduction_rate,
        "unapproved_absent_rate": unapproved_absent_rate,
        "penalty_deduction_rate": penalty_deduction_rate,
        "late_deduction_rate": late_deduction_rate,
        "is_continuous_lwp_gross": is_continuous_lwp_gross,
        "is_period_leave_gross": is_period_leave_gross,
        "leave_late_deduction_total": leave_late_deduction_total,
        "calculate_attendance_deductions_through_earned_salary": earned_salary_mode,
        "proportionally_reduce_earnings_for_attendance_deductions": (
            proportional_earning_reduction
        ),
    }



def _total_unpaid_days(doc):
    """Full unpaid bucket: genuine absence plus every C&R penalty.

    HRMS computes this into absent_days; we snapshot it before absent_days is
    narrowed to genuine absence, so a recompute never loses the penalty half.
    """
    if doc.meta.has_field("custom_total_unpaid_days"):
        # Zero reads as "never snapshotted" -- slips saved before this field existed
        # carry the real bucket on absent_days, and trusting their 0 would drop it.
        # When the bucket genuinely is 0, absent_days is 0 too, so the answer is same.
        stored = flt(doc.get("custom_total_unpaid_days") or 0)
        if stored:
            return stored
    return flt(doc.absent_days or 0)


def days_outside_employment(doc):
    """Working days in the period before joining or after relieving.

    Counted off the calendar, not Attendance: nothing is marked for an employee
    before they join or once a relieving date is set. Holidays drop out only when
    the daily rate is spread over working days alone; on a calendar divisor (fixed
    30, days in the period or BS month, a period override) a weekend after leaving
    is a day of pay like any other, and leaving it out paid a leaver for every
    Saturday and Sunday after the relieving date. See
    custom_code/payroll/employment_window.py for the policy.
    """
    return _count_outside_dates(doc, keep_holidays=divisor_includes_holidays(doc))


def days_cut_by_hrms(doc):
    """The days HRMS itself took out of payment_days for joining / relieving.

    HRMS counts holidays among them only when Payroll Settings counts holidays as
    working days. Leave mode hands exactly these back to payment_days; the
    absence charged for them is days_outside_employment(), which can be larger.
    """
    return _count_outside_dates(
        doc,
        keep_holidays=bool(
            cint(
                frappe.get_cached_value(
                    "Payroll Settings", None, "include_holidays_in_total_working_days"
                )
            )
        ),
    )


def _count_outside_dates(doc, keep_holidays):
    from nepal_hrms.custom_code.payroll.employment_window import dates_outside_employment

    dates = dates_outside_employment(
        doc.start_date, doc.end_date, doc.joining_date, doc.relieving_date
    )
    if not dates:
        return 0.0
    if not keep_holidays:
        holidays = {
            getdate(d) for d in doc.get_holidays_for_employee(min(dates), max(dates))
        }
        dates = [d for d in dates if d not in holidays]
    return flt(len(dates))


def divisor_includes_holidays(doc):
    """Whether the slip's daily rate is spread over holidays as well as working days.

    True for every calendar basis and for Payroll Settings counting holidays as
    working days; False only for "Working Days in Period" without that setting,
    where a holiday carries no pay of its own.
    """
    if cint(
        frappe.get_cached_value(
            "Payroll Settings", None, "include_holidays_in_total_working_days"
        )
    ):
        return True

    from nepal_hrms.custom_code.payroll.period import (
        BASIS_FIXED,
        BASIS_WORKING,
        get_period_override,
        get_settings,
    )

    period_start, _period_end = payroll_window(doc)
    override = get_period_override(
        period_start,
        company=doc.get("company"),
        created_on=doc.get("creation") or frappe.utils.today(),
    )
    if override and cint(override.total_days_override) > 0:
        return True
    return (get_settings().get("daily_rate_basis") or BASIS_FIXED) != BASIS_WORKING


def payroll_window(doc):
    """The whole payroll period behind a slip dated to a joining or relieving day.

    Every other slip keeps its own dates. See employment_window.payroll_window.
    """
    from nepal_hrms.custom_code.payroll.employment_window import payroll_window as window

    start, end = getdate(doc.start_date), getdate(doc.end_date)
    joining = getattr(doc, "joining_date", None)
    relieving = getattr(doc, "relieving_date", None)
    # Only someone joining on or after the slip's start, or leaving by its end,
    # can widen it, so nobody else pays for the calendar lookup.
    if not (
        (joining and getdate(joining) >= start) or (relieving and getdate(relieving) <= end)
    ):
        return start, end

    from nepal_hrms.custom_code.payroll.period import period_containing

    period_start, period_end, _days = period_containing(start)
    return window(start, end, period_start, period_end, joining, relieving)


def slip_daily_divisor(doc):
    """(divisor, basis) for a slip's per-day rates, snapshotted on first calculation.

    A later Nepal Payroll Period Override must not restate pay that already
    exists, so a slip that carries a snapshot keeps using it.
    """
    from nepal_hrms.custom_code.payroll.period import resolve_daily_divisor

    snapshot = flt(getattr(doc, "custom_daily_divisor_used", 0))
    if snapshot > 0:
        working_days, divisor_basis = snapshot, "snapshot on slip"
    else:
        # The whole period, not a joiner's stub: the divisor must match the one
        # every other slip in the period gets; only the payable days differ.
        period_start, period_end = payroll_window(doc)
        working_days, divisor_basis = resolve_daily_divisor(
            period_start,
            period_end,
            working_days=doc.total_working_days,
            company=doc.company,
            created_on=getattr(doc, "creation", None) or frappe.utils.today(),
        )
        if hasattr(doc, "custom_daily_divisor_used"):
            doc.custom_daily_divisor_used = flt(working_days)
    if hasattr(doc, "custom_daily_divisor_basis"):
        doc.custom_daily_divisor_basis = divisor_basis
    return working_days, divisor_basis


def apply_manual_absent_days(doc, manual_absent, calculated_absent):
    """Keep user-edited absent days and adjust payment days by the delta."""
    manual_absent = max(flt(manual_absent), 0.0)
    calculated_absent = flt(calculated_absent)
    delta = manual_absent - calculated_absent
    if abs(delta) > 1e-9:
        doc.payment_days = max(flt(doc.payment_days) - delta, 0.0)
        # A sync pulled this figure straight off Attendance; calling that "manual"
        # would send the reader looking for an edit nobody made.
        if not cint(getattr(getattr(doc, "flags", None), "absent_days_from_attendance", 0)):
            frappe.msgprint(
                _("Absent Days set manually. Attendance had {0} absent day(s).").format(
                    calculated_absent
                ),
                indicator="orange",
                alert=True,
            )
    doc.absent_days = manual_absent
    return manual_absent


def _manual_absent_override_enabled(doc):
    if cint(getattr(doc.flags, "use_manual_absent_days", 0)):
        return True
    if doc.meta.has_field("custom_absent_days_manual"):
        return cint(doc.get("custom_absent_days_manual"))
    return False


class CustomSalarySlip(SalarySlip):
    def validate(self):
        validate_payroll_entry_period(self)
        self._seed_absence_from_attendance()
        if _manual_absent_override_enabled(self):
            self.flags.use_manual_absent_days = 1
        super().validate()

    def _seed_absence_from_attendance(self):
        """A new slip starts from what Attendance says, not from zero.

        Payroll Settings payroll_based_on = "Leave" makes HRMS ignore Attendance
        entirely, so a slip created from a Payroll Entry arrived with absent_days
        = 0 and stayed that way until someone pressed Sync with Attendance. Only
        new slips are seeded: once a slip exists, its figures are the payroll
        officer's to keep or to refresh with the button.
        """
        if not self.is_new():
            return
        if cint(getattr(self.flags, "skip_attendance_seed", 0)):
            return
        if not (self.employee and self.start_date and self.end_date):
            return
        try:
            from nepal_hrms.api.salary_slip_sync import seed_absence_from_attendance

            seed_absence_from_attendance(self)
        except Exception:
            # Never block payroll over this: the button is still there.
            frappe.log_error(
                frappe.get_traceback(), "Nepal HRMS: attendance seed on slip creation"
            )

    @contextmanager
    def _counting_period(self):
        """Run a block over the full span this slip's days are counted on.

        A slip dated from a mid-period joining day (or to a relieving day) goes
        back to its whole payroll period, so its working days match everyone
        else's and the days outside employment are charged. The fiscal year's
        opening period also moves back to BS day 29 of the prior month.

        HRMS derives working days, holidays and attendance from self.start_date
        and end_date, so the span has to move for the whole calculation, not just
        our own scans. The stored dates are restored afterwards: they name the
        document and belong to the Payroll Entry.
        """
        from nepal_hrms.custom_code.payroll.bs_period import effective_start_date

        original = (self.start_date, self.end_date)
        start, end = payroll_window(self)
        self.start_date, self.end_date = start, end
        try:
            start = effective_start_date(self)
        finally:
            self.start_date, self.end_date = original
        if getdate(start) == getdate(original[0]) and getdate(end) == getdate(original[1]):
            yield
            return
        self.start_date, self.end_date = start, end
        try:
            yield
        finally:
            self.start_date, self.end_date = original

    def get_working_days_details(self, lwp=None, for_preview=0, lwp_days_corrected=None):
        with self._counting_period():
            return self._get_working_days_details(
                lwp=lwp, for_preview=for_preview, lwp_days_corrected=lwp_days_corrected
            )

    def _get_working_days_details(self, lwp=None, for_preview=0, lwp_days_corrected=None):
        use_manual_absent = _manual_absent_override_enabled(self)
        # A resave starts from the full bucket, not the narrowed absent_days the
        # previous run left behind -- otherwise every save sheds the penalties.
        manual_absent = flt(_total_unpaid_days(self)) if use_manual_absent else None

        # lwp_days_corrected is HRMS 16's Payroll Correction hand-back; stock adds
        # it to payment_days itself, after verifying it against the corrections.
        super().get_working_days_details(
            lwp=lwp, for_preview=for_preview, lwp_days_corrected=lwp_days_corrected
        )

        if not for_preview:
            change = self._count_days_outside_employment_as_absent()
            if manual_absent is not None:
                manual_absent += change

        if manual_absent is not None and not for_preview:
            calculated_absent = flt(self.absent_days)
            apply_manual_absent_days(self, manual_absent, calculated_absent)

        if not for_preview and self.meta.has_field("custom_total_unpaid_days"):
            self.custom_total_unpaid_days = flt(self.absent_days)

        if not for_preview:
            self._restore_attendance_escaped_days()

        # Formulas may have already run against stale absent_days; force a rebuild.
        for attr in ("_nepal_hr_variables_loaded", "_nepal_hr_vars"):
            if hasattr(self, attr):
                delattr(self, attr)

    def _count_days_outside_employment_as_absent(self):
        """Turn the days HRMS cut off at joining / relieving into absences.

        Returns how much the stored absence bucket has to move by, so the manual
        path can carry the same change.

        The count is kept on custom_days_outside_employment because the bucket
        persists across saves (custom_total_unpaid_days, or absent_days itself in
        Leave mode): only the difference from the last save is added, so a resave
        never charges the days twice and a date set or moved after the slip was
        made still lands. Without the field there is nowhere to keep it, and the
        days stay outside the period as HRMS leaves them.
        """
        if not self.meta.has_field("custom_days_outside_employment"):
            return 0.0

        days = days_outside_employment(self)
        previous = flt(self.get("custom_days_outside_employment"))
        self.custom_days_outside_employment = days

        if frappe.get_cached_value("Payroll Settings", None, "payroll_based_on") == "Attendance":
            # HRMS recounts absent_days from Attendance on every save and has
            # already left these days out of payment_days, as it does for any
            # absence. They only join the fresh count.
            self.absent_days = flt(self.absent_days) + days
        else:
            # Leave mode charges absence through the attendance deduction and
            # keeps it in payment_days, so the days HRMS cut go back in -- those
            # only, never the holidays added to the charge, or payment_days would
            # pass total_working_days -- and the carried-over absent_days moves by
            # what changed since last save.
            self.payment_days = flt(self.payment_days) + days_cut_by_hrms(self)
            self.absent_days = flt(self.absent_days) + days - previous
        return days - previous

    def _restore_attendance_escaped_days(self):
        """Give back every payment day attendance took, for an escaped employee.

        HRMS subtracts LWP *and* the attendance bucket -- absent, unmarked days
        and half-absent days -- from payment_days, folding the latter three into
        absent_days as it goes. absent_days is therefore exactly the attendance
        share of the reduction, so adding it back leaves the LWP share standing
        and nothing else. Zeroing it here is what also keeps the deduction
        pipeline quiet: total_absent_days, the unapproved-absence charge and the
        period-leave gross threshold all read this figure through
        _total_unpaid_days(), so they see a clean attendance month too.
        """
        if not self.employee:
            return

        from nepal_hrms.custom_code.policy_escape import get_policy_escapes_for_period

        escapes = get_policy_escapes_for_period(
            self.employee, self.start_date, self.end_date
        )
        if not cint(escapes.escape_attendance_deduction):
            return

        absent = flt(self.absent_days)
        if absent > 0:
            # total_working_days is the ceiling: LWP has already come out of
            # payment_days and must stay out.
            self.payment_days = min(
                flt(self.payment_days) + absent,
                max(flt(self.total_working_days) - flt(self.leave_without_pay), 0.0),
            )
        self.absent_days = 0.0
        if self.meta.has_field("custom_total_unpaid_days"):
            self.custom_total_unpaid_days = 0.0

    @frappe.whitelist()
    def process_salary_based_on_working_days(self, use_manual_absent=0):
        if cint(use_manual_absent):
            self.flags.use_manual_absent_days = 1
            if self.meta.has_field("custom_absent_days_manual"):
                self.custom_absent_days_manual = 1
        self.get_working_days_details(lwp=self.leave_without_pay)
        self.calculate_net_pay()

    def calculate_lwp_or_ppl_based_on_leave_application(
        self, holidays, half_day_holidays, working_days_list, daily_wages_fraction_for_half_day
    ):
        """Let Leave Type.include_holiday decide, as the setting promises.

        HRMS strips holidays out of working_days_list before this runs whenever
        Payroll Settings.include_holidays_in_total_working_days is off, so its own
        `if not leave.include_holiday and d in holidays: continue` never sees them
        and a holiday inside an LWP stretch is silently free. Hand the holidays back
        and that test does its job -- leave types that exclude holidays still skip
        them, and the Monthly Attendance Sheet BS and the slip agree on the count.

        HRMS 16 passes full-day holidays here and half-day holidays separately. A
        half-day holiday is still in working_days_list (it is half a working day),
        so only the full-day ones need handing back.
        """
        start = getdate(self.start_date)
        end = getdate(self.actual_end_date or self.end_date)
        days = list(working_days_list)
        known = {getdate(day) for day in days}
        for holiday in holidays or []:
            day = getdate(holiday)
            if start <= day <= end and day not in known:
                days.append(day)
        days.sort()

        return super().calculate_lwp_or_ppl_based_on_leave_application(
            holidays, half_day_holidays, days, daily_wages_fraction_for_half_day
        )

    def calculate_lwp_ppl_and_absent_days_based_on_attendance(
        self,
        holidays,
        half_day_holidays,
        daily_wages_fraction_for_half_day,
        consider_marked_attendance_on_holidays,
    ):
        lwp, absent = super().calculate_lwp_ppl_and_absent_days_based_on_attendance(
            holidays,
            half_day_holidays,
            daily_wages_fraction_for_half_day,
            consider_marked_attendance_on_holidays,
        )
        # `holidays` is full-day holidays only in HRMS 16. Stock already counts an
        # Absent on a half-day holiday (as half a day), so the sandwich top-up is
        # still owed for exactly the days in this list.
        extra = count_sandwich_holiday_absents(
            self.employee,
            self.get_employee_attendance(self.start_date, self.actual_end_date),
            holidays,
            already_counting_holiday_attendance=bool(
                cint(consider_marked_attendance_on_holidays)
            ),
            joining_date=self.joining_date,
            relieving_date=self.relieving_date,
        )
        return lwp, flt(absent) + extra

    def _set_evaluated_components(self):
        """Hand stock the structure rows unevaluated, so the slip works them out.

        HRMS 16 asks the Salary Structure Assignment for each component's
        full-cycle amount and reuses it as the slip row's default_amount. The
        assignment has no payroll period, though, and Nepal amounts depend on
        one: overtime hours, the CIT election in force, the leave and late
        deduction, the amounts typed in the assignment's table. Tax projects the
        rest of the year from default_amount, so a period-blind figure there
        changes the TDS.

        Stock already re-evaluates, against the slip's own context, any row whose
        condition the assignment could not settle (condition_met is false). Every
        row is handed over that way, which is how HRMS 15 computed default_amount.
        """
        structure = frappe.get_cached_doc("Salary Structure", self.salary_structure)
        self._evaluated_components = frappe._dict(
            (parentfield, [_unevaluated_row(row) for row in structure.get(parentfield) or []])
            for parentfield in COMPONENT_PARENTFIELDS
        )

    def get_data_for_eval(self):
        data, default_data = super().get_data_for_eval()
        # default_data is the full, un-prorated cycle. HRMS 15 reset these here;
        # HRMS 16 left that to the assignment's own evaluation, which this class
        # does not use for slip rows (see _set_evaluated_components).
        default_data.payment_days = default_data.total_working_days
        default_data.leave_without_pay = 0
        default_data.absent_days = 0
        return data, default_data

    def add_structure_components(self, component_type):
        super().add_structure_components(component_type)
        if not (self.salary_structure or "").startswith("Nepal Payroll - "):
            return
        if component_type == "earnings":
            self._add_assignment_allowance_earnings()
        elif component_type == "deductions":
            self._add_assignment_deductions()

    def _add_assignment_allowance_earnings(self):
        """Replace aggregate structure rows with one earning per SSA allowance row."""
        from nepal_hrms.custom_code.payroll.salary_breakdown import get_allowance_rows

        # Submitted structures created before this change can remain cached during
        # a worker's lifetime. Never pay their aggregate rows as well as the new
        # component-wise rows.
        self.set(
            "earnings",
            [
                row
                for row in self.earnings
                if not (
                    (row.salary_component or "").startswith("Other Allowance - ")
                    or (row.salary_component or "").startswith("Miscellaneous Allowance - ")
                )
            ],
        )

        assignment = getattr(self, "_salary_structure_assignment", None) or {}
        amounts_by_component = {}
        for row in get_allowance_rows(assignment.get("name")):
            if row.salary_component:
                amounts_by_component[row.salary_component] = flt(
                    amounts_by_component.get(row.salary_component)
                ) + flt(row.amount)

        for component, amount in amounts_by_component.items():
            component_data = get_salary_component_data(component)
            if not component_data:
                frappe.throw(
                    _("Salary Component {0} used in Other Allowances does not exist.").format(
                        frappe.bold(component)
                    )
                )
            self.update_component_row(
                component_data,
                amount,
                "earnings",
                data=self.data,
                default_amount=amount,
                remove_if_zero_valued=True,
            )

    def _add_assignment_deductions(self):
        """Nepal structures take ticked deductions straight from the SSA table."""
        from nepal_hrms.custom_code.payroll.salary_breakdown import get_allowance_rows

        assignment = getattr(self, "_salary_structure_assignment", None) or {}
        amounts_by_component = {}
        for row in get_allowance_rows(assignment.get("name"), component_type="Deduction"):
            if _amount_from_assignment(row.salary_component):
                amounts_by_component[row.salary_component] = flt(
                    amounts_by_component.get(row.salary_component)
                ) + flt(row.amount)

        for component, amount in amounts_by_component.items():
            self.update_component_row(
                get_salary_component_data(component),
                amount,
                "deductions",
                data=self.data,
                default_amount=amount,
                remove_if_zero_valued=True,
            )

    def calculate_component_amounts(self, component_type):
        for row in self.get(component_type) or []:
            row.flags.nepal_earned_salary_adjusted = False

        super().calculate_component_amounts(component_type)
        if component_type != "earnings":
            return

        self._populate_fixed_earning_amounts()
        if self._earned_salary_mode_enabled():
            self._apply_attendance_deduction_to_earnings()
        self._set_fixed_gross_pay()

    def get_amount_based_on_payment_days(self, row):
        if getattr(
            getattr(row, "flags", None),
            "nepal_earned_salary_adjusted",
            False,
        ):
            return flt(row.amount), flt(row.additional_amount)
        return super().get_amount_based_on_payment_days(row)

    # The form calls this on every amount edit and row add/remove; an override
    # without the decorator is not whitelisted and every such call is refused.
    @frappe.whitelist()
    def set_totals(self):
        super().set_totals()
        if self.salary_slip_based_on_timesheet:
            return

        # Stock set_totals() blindly sums every row and is also called by the
        # editable grids. Keep informational attendance rows out on manual
        # amount/exchange-rate edits just as calculate_net_pay() does.
        self.gross_pay = self.get_component_totals("earnings")
        self.total_deduction = self.get_component_totals("deductions")
        self.net_pay = (
            flt(self.gross_pay)
            - flt(self.total_deduction)
            - flt(self.get("total_loan_repayment"))
        )
        self.set_base_totals()

    def add_tax_components(self):
        # Stock calls this only after every regular deduction has been added.
        # Scale contributions and neutralise the informational attendance row
        # before TDS reads the current earnings and deductions.
        self._restore_attendance_deduction_flags()
        self._populate_fixed_deduction_amounts()
        if self._earned_salary_mode_enabled():
            self._scale_contribution_deductions()
            self._make_attendance_deduction_informational()
        self._make_taken_from_earnings_informational()
        return super().add_tax_components()

    def _earned_salary_mode_enabled(self):
        from nepal_hrms.custom_code.attendance_policy import get_hr_settings

        return bool(
            _check_setting(
                get_hr_settings(),
                "calculate_attendance_deductions_through_earned_salary",
                default=1,
            )
        )

    @staticmethod
    def _regular_component_amount(row):
        if row.additional_salary:
            # An overwrite row carries default_amount plus a positive or
            # negative delta. Its effective amount is the allocatable salary;
            # an additional-only row (default_amount == 0) is not contractual
            # fixed salary and must remain untouched.
            if flt(row.default_amount):
                return flt(max(flt(row.amount), 0), 2)
            return 0.0
        if flt(row.default_amount):
            return flt(max(flt(row.default_amount), 0), 2)
        return flt(max(flt(row.amount) - flt(row.additional_amount), 0), 2)

    @staticmethod
    def _preserved_additional_amount(row):
        if row.additional_salary:
            return flt(row.amount) if not flt(row.default_amount) else 0.0
        return flt(row.additional_amount)

    @staticmethod
    def _set_fixed_amount(row, amount):
        if row.meta.has_field("custom_fixed_amount"):
            row.custom_fixed_amount = flt(amount, row.precision("amount"))

    def _populate_fixed_earning_amounts(self):
        for row in self.get("earnings") or []:
            self._set_fixed_amount(row, self._regular_component_amount(row))

    def _populate_fixed_deduction_amounts(self):
        for row in self.get("deductions") or []:
            self._set_fixed_amount(row, self._regular_component_amount(row))

    def _set_fixed_gross_pay(self):
        if not self.meta.has_field("custom_fixed_gross_pay"):
            return
        self.custom_fixed_gross_pay = flt(
            sum(
                flt(row.custom_fixed_amount)
                for row in (self.get("earnings") or [])
                if not cint(row.do_not_include_in_total)
            ),
            self.precision("custom_fixed_gross_pay"),
        )

    def _allowance_component_names(self):
        if hasattr(self, "_nepal_allowance_component_names"):
            return self._nepal_allowance_component_names

        from nepal_hrms.custom_code.payroll.salary_breakdown import get_allowance_rows

        assignment = getattr(self, "_salary_structure_assignment", None) or {}
        self._nepal_allowance_component_names = {
            row.salary_component
            for row in get_allowance_rows(assignment.get("name"))
            if row.salary_component
        }
        return self._nepal_allowance_component_names

    def _has_attendance_deduction_component(self):
        components = getattr(self, "_evaluated_components", None)
        if not components:
            return False
        return any(
            _is_attendance_deduction(row.salary_component)
            for row in (components.get("deductions") or [])
        )

    def _fixed_salary_components(self, settings):
        allowance_components = self._allowance_component_names()
        include_grade = bool(
            _check_setting(settings, "include_grade_in_ssf_base", default=1)
        )
        include_da = bool(_check_setting(settings, "include_da_in_ssf_base", default=0))
        components = []
        rows = {}

        for index, row in enumerate(self.get("earnings") or []):
            name = row.salary_component
            contributes = False
            is_fixed_salary = False
            is_grade = False

            if _matches_component(name, BASIC_EARNING_COMPONENTS):
                is_fixed_salary = contributes = True
            elif _matches_component(name, DA_EARNING_COMPONENTS):
                is_fixed_salary = True
                contributes = include_da
            elif _matches_component(name, GRADE_EARNING_COMPONENTS):
                is_fixed_salary = is_grade = True
                contributes = include_grade
            elif (
                name in allowance_components
                or _matches_component(name, OTHER_ALLOWANCE_COMPONENTS)
            ):
                is_fixed_salary = True

            amount = self._regular_component_amount(row)
            if not is_fixed_salary or amount <= 0:
                continue

            key = index
            rows[key] = row
            components.append(
                {"key": key, "amount": amount, "contributes": contributes, "grade": is_grade}
            )

        return components, rows

    def _apply_attendance_deduction_to_earnings(self):
        from nepal_hrms.custom_code.attendance_policy import get_hr_settings

        self._earned_salary_result = None
        if not self._has_attendance_deduction_component():
            return

        settings = get_hr_settings()
        variables = getattr(self, "_nepal_hr_vars", {})
        attendance_deduction = flt(variables.get("leave_late_deduction_total"), 2)
        components, rows = self._fixed_salary_components(settings)
        if not components:
            return

        result = allocate_attendance_deduction(
            components,
            attendance_deduction,
            proportional=bool(
                _check_setting(
                    settings,
                    "proportionally_reduce_earnings_for_attendance_deductions",
                    default=0,
                )
            ),
            grade_last=grade_taken_last(getattr(self, "company", None), settings),
        )
        self._earned_salary_result = frappe._dict(result)

        for key, earned_amount in result["earned_amounts"].items():
            row = rows[key]
            row.amount = flt(
                earned_amount
                + CustomSalarySlip._preserved_additional_amount(row),
                row.precision("amount"),
            )
            row.flags.nepal_earned_salary_adjusted = True

        fixed_base = flt(result["fixed_contribution_base"])
        earned_base = flt(result["earned_contribution_base"])
        ratio = earned_base / fixed_base if fixed_base else 1.0
        for row in self.get("earnings") or []:
            if not _matches_component(
                row.salary_component, EMPLOYER_CONTRIBUTION_EARNINGS
            ):
                continue
            fixed_amount = self._regular_component_amount(row)
            if fixed_amount <= 0:
                continue
            row.amount = flt(
                fixed_amount * self._contribution_ratio(row, ratio)
                + CustomSalarySlip._preserved_additional_amount(row),
                row.precision("amount"),
            )
            row.flags.nepal_earned_salary_adjusted = True

        variables.update(
            {
                "attendance_deduction_applied_to_earnings": result[
                    "applied_deduction"
                ],
                "attendance_deduction_unapplied": result["unapplied_deduction"],
                "fixed_basic_remuneration": fixed_base,
                "earned_basic_remuneration": earned_base,
            }
        )

    def _ssf_independent_of_leave(self):
        """Attendance Policy Escape "SSF Amount Independent of Leave" for this period."""
        if not self.employee:
            return False
        from nepal_hrms.custom_code.policy_escape import get_policy_escapes_for_period

        return bool(
            cint(
                get_policy_escapes_for_period(
                    self.employee, self.start_date, self.end_date
                ).get("escape_ssf_earned_scaling")
            )
        )

    def _contribution_ratio(self, row, ratio):
        """The earned/fixed ratio, or 1.0 for SSF rows of an escaped employee.

        Earnings still carry the attendance deduction; only SSF stays on the
        fixed contractual amount. PF and gratuity keep scaling.
        """
        if ratio != 1.0 and _matches_component(row.salary_component, SSF_CONTRIBUTIONS):
            if self._ssf_independent_of_leave():
                return 1.0
        return ratio

    def _scale_contribution_deductions(self):
        result = getattr(self, "_earned_salary_result", None)
        if not result:
            return

        fixed_base = flt(result.get("fixed_contribution_base"))
        earned_base = flt(result.get("earned_contribution_base"))
        ratio = earned_base / fixed_base if fixed_base else 1.0
        for row in self.get("deductions") or []:
            if not _matches_component(row.salary_component, CONTRIBUTION_DEDUCTIONS):
                continue
            fixed_amount = self._regular_component_amount(row)
            if fixed_amount <= 0:
                continue
            row.amount = flt(
                fixed_amount * self._contribution_ratio(row, ratio)
                + CustomSalarySlip._preserved_additional_amount(row),
                row.precision("amount"),
            )
            row.flags.nepal_earned_salary_adjusted = True

    def _restore_attendance_deduction_flags(self):
        """Reset row flags before applying the current setting.

        Salary Detail rows are reused when a draft slip recalculates. Stock HRMS
        does not refresh these metadata flags on an existing row, so a slip that
        was once informational would otherwise stay excluded after the setting
        is disabled or an oversized deduction leaves a real residual.
        """
        for row in self.get("deductions") or []:
            if not (
                _matches_component(row.salary_component, ATTENDANCE_DEDUCTION_COMPONENTS)
                or _taken_from_earnings(row.salary_component)
            ):
                continue
            values = frappe.get_cached_value(
                "Salary Component",
                row.salary_component,
                [
                    "do_not_include_in_total",
                    "do_not_include_in_accounts",
                    "exempted_from_income_tax",
                ],
            ) or (0, 0, 0)
            (
                row.do_not_include_in_total,
                row.do_not_include_in_accounts,
                row.exempted_from_income_tax,
            ) = (cint(value) for value in values)

    def _make_attendance_deduction_informational(self):
        result = getattr(self, "_earned_salary_result", None)
        if not result:
            return

        rows = [
            row
            for row in self.get("deductions") or []
            if _is_attendance_deduction(row.salary_component)
        ]
        if not rows:
            return

        unapplied = flt(result.get("unapplied_deduction"), 2)
        if unapplied:
            # A deduction larger than every fixed earning cannot be represented
            # by non-negative earned rows. Keep only that residual as a real
            # deduction so the complete penalty is still collected.
            original_total = flt(sum(flt(row.amount) for row in rows), 2)
            remaining = unapplied
            for index, row in enumerate(rows):
                if index == len(rows) - 1:
                    amount = remaining
                else:
                    amount = (
                        flt(unapplied * flt(row.amount) / original_total, 2)
                        if original_total
                        else 0
                    )
                    remaining = flt(max(remaining - amount, 0), 2)
                row.amount = flt(amount, row.precision("amount"))
            return

        for row in rows:
            _show_only(row)

    def _make_taken_from_earnings_informational(self):
        """Show-only for every other deduction ticked as already taken from earnings.

        The attendance deduction is settled above, against what the earned-salary
        pass actually took. Any other ticked component is the setup's word that
        its amount is already out of the earnings, so the row only reports it.
        """
        for row in self.get("deductions") or []:
            if _matches_component(row.salary_component, ATTENDANCE_DEDUCTION_COMPONENTS):
                continue
            if _taken_from_earnings(row.salary_component):
                _show_only(row)

    def _inject_cit_contribution(self, data):
        """Expose the effective CIT election to formulas and snapshot this period."""
        from nepal_hrms.custom_code.payroll.retirement_tax import get_cit_contribution

        period_start = getdate(data.get("start_date") or self.start_date)
        election = get_cit_contribution(self.employee, period_start)
        data["cit_contribution"] = flt(election.monthly_amount)

        if period_start == getdate(self.start_date):
            self.custom_cit_contribution_reference = election.name
            self.custom_cit_contribution_amount = flt(election.monthly_amount)

    def _inject_salary_allowances(self, data):
        """Expose Nepal Salary Allowance rows to formulas as nsa_<abbr>.

        SSA scalar fields arrive automatically (SalarySlip selects "*"); child
        tables do not. This must run on *every* pass: calculate_net_pay() can be
        invoked more than once per save and builds a fresh `data` dict each time.
        """
        if not hasattr(self, "_nepal_allowance_map"):
            try:
                from nepal_hrms.custom_code.payroll.salary_breakdown import get_allowance_map

                ssa = getattr(self, "_salary_structure_assignment", None) or {}
                self._nepal_allowance_map = get_allowance_map(ssa.get("name"))
            except Exception:
                frappe.log_error(
                    frappe.get_traceback(), "Nepal salary allowance injection failed"
                )
                self._nepal_allowance_map = {}
        data.update(self._nepal_allowance_map)
        data.setdefault("nsa_other_allowance", 0)

    def eval_condition_and_formula(self, struct_row, data):
        self._inject_salary_allowances(data)
        self._inject_cit_contribution(data)
        if not hasattr(self, "_nepal_hr_variables_loaded"):
            compute_nepal_hr_variables(self, data)
            self._nepal_hr_variables_loaded = True
        else:
            for k, v in getattr(self, "_nepal_hr_vars", {}).items():
                data.setdefault(k, v)

        # Existing submitted Nepal structures may still have a blank formula on
        # their CIT row. Resolve it here as well as configuring new structures.
        if struct_row.salary_component == "CIT":
            return flt(data.get("cit_contribution"))

        if _amount_from_assignment(struct_row.salary_component):
            struct_row = self._row_with_assignment_amount(struct_row)

        return super().eval_condition_and_formula(struct_row, data)

    def _row_with_assignment_amount(self, struct_row):
        """A copy of the structure row carrying the SSA table amount, no formula.

        Stock then applies the row's condition, sets data[abbr] and handles the
        tax and payment-days flags exactly as for a fixed amount. A copy, because
        the same row is evaluated again for default_amount and for tax projection.
        """
        from nepal_hrms.custom_code.payroll.salary_breakdown import get_assignment_amount

        assignment = getattr(self, "_salary_structure_assignment", None) or {}
        row = copy.copy(struct_row)
        row.amount_based_on_formula = 0
        row.formula = None
        row.amount = get_assignment_amount(assignment.get("name"), struct_row.salary_component)
        return row

    def compute_current_and_future_taxable_earnings(self):
        super().compute_current_and_future_taxable_earnings()
        # Stock forecasts the rest of the year as this month's taxable earnings
        # repeated; take the one-off earnings back out of that forecast. This
        # month still counts them through current_structured_taxable_earnings.
        future_periods = round(flt(self.remaining_sub_periods)) - 1
        if future_periods <= 0:
            return
        one_off = one_off_taxable_earnings(self.earnings) * future_periods
        if not one_off:
            return
        self.future_structured_taxable_earnings = flt(self.future_structured_taxable_earnings) - one_off
        self.future_structured_taxable_earnings_before_exemption = (
            flt(self.future_structured_taxable_earnings_before_exemption) - one_off
        )

    def compute_taxable_earnings_for_year(self):
        super().compute_taxable_earnings_for_year()

        from nepal_hrms.custom_code.payroll.retirement_tax import (
            apply_retirement_cap_to_taxable_earnings,
        )

        apply_retirement_cap_to_taxable_earnings(self)

    def compute_annual_deductions_before_tax_calculation(self):
        # Stock repeats every tax-exempt structure deduction for each remaining
        # month. Hide the exemption on the ones that must not be repeated for the
        # length of that call; months already paid and this one still count
        # through their own slip rows.
        masked = [
            row
            for row in (getattr(self, "_evaluated_components", None) or frappe._dict()).get("deductions") or []
            if cint(row.exempted_from_income_tax) and _skips_tax_projection(row.salary_component)
        ]
        for row in masked:
            row.exempted_from_income_tax = 0
        try:
            stock_deductions = super().compute_annual_deductions_before_tax_calculation()
        finally:
            for row in masked:
                row.exempted_from_income_tax = 1

        if not getattr(self, "tax_slab", None) or not self.tax_slab.allow_tax_exemption:
            return stock_deductions

        from nepal_hrms.custom_code.payroll.retirement_tax import capped_annual_deductions

        return capped_annual_deductions(self, stock_deductions)

    def on_submit(self):
        if self.net_pay < 0:
            frappe.msgprint(_("Warning: Submitted salary slip with negative Net Pay."))

        self.set_status()
        self.update_status(self.name)

        make_loan_repayment_entry(self)

        if not frappe.flags.via_payroll_entry and not frappe.flags.in_patch:
            email_salary_slip = cint(frappe.db.get_single_value("Payroll Settings", "email_salary_slip_to_employee"))
            if email_salary_slip:
                self.email_salary_slip()

        self.update_payment_status_for_gratuity_and_leave_encashment()
        # HRMS 16: accruals and payouts of flexible benefits go to the benefit ledger.
        self.create_benefits_ledger_entry()

    def compute_income_tax_breakup(self):
        super().compute_income_tax_breakup()

        if not hasattr(self, "remaining_sub_periods"):
            return

        retirement = getattr(self, "_nepal_retirement_tax", frappe._dict())
        assessable = flt(retirement.get("assessable_employment_income"))
        contributions = flt(retirement.get("actual_contributions"))
        one_third_limit = flt(retirement.get("one_third_limit"))
        annual_limit = flt(retirement.get("annual_limit"))
        allowed_retirement = flt(retirement.get("allowed_deduction"))
        annual_taxable = flt(self.get("annual_taxable_amount", 0))
        total_tax = flt(self.get("total_structured_tax_amount", 0))
        tax_deducted = flt(
            self.get("previous_total_paid_taxes", self.get("income_tax_deducted_till_date", 0))
        )
        remaining_tax = flt(max(total_tax - tax_deducted, 0), 2)
        remaining_months = self.remaining_sub_periods
        current_tax = flt(self.get("current_month_income_tax", 0))
        annual_deductions = flt(self.get("deductions_before_tax_calculation", 0))

        self.custom_assessable_employment_income = assessable
        self.custom_one_third_assessable_income = one_third_limit
        self.custom_total_retirement_contribution = contributions
        self.custom_annual_retirement_limit = annual_limit
        self.custom_allowed_retirement_deduction = allowed_retirement
        self.custom_annual_taxable_deductions = annual_deductions
        self.custom_projected_annual_tds = total_tax
        self.custom_tds_paid_till_date = tax_deducted
        self.custom_remaining_payroll_periods = remaining_months
        self.custom_current_period_tds = current_tax

        from nepal_hrms.custom_code.payroll.tax_exemptions import other_exemption_lines

        other_exemptions = other_exemption_lines(self, allowed_retirement)
        non_taxable = flt(self.get("non_taxable_earnings"))
        non_taxable_components = sorted(
            {
                row.salary_component
                for row in self.get("earnings") or []
                if flt(row.amount)
                and not cint(frappe.get_cached_value("Salary Component", row.salary_component, "is_tax_applicable"))
            }
        )
        assessable_note = (
            _("after leaving out non-taxable earnings of {0} ({1})").format(
                frappe.utils.fmt_money(non_taxable), ", ".join(non_taxable_components) or _("non-taxable components")
            )
            if non_taxable
            else None
        )

        rows = [
            ("Annual Assessable Employment Income", assessable, assessable_note),
            ("Projected SSF / PF / Gratuity / CIT", contributions, None),
            ("One-third of Assessable Income", one_third_limit, None),
            ("Annual Retirement Ceiling", annual_limit, None),
            ("Allowed Retirement Deduction", allowed_retirement, "min(actual, one-third, NPR 500,000)"),
            *[
                (_("Less: {0}").format(line["label"]), line["amount"], line["note"])
                for line in other_exemptions
            ],
            ("Annual Taxable Amount", annual_taxable, None),
            ("Total Annual Tax (Projected)", total_tax, None),
            ("Tax Deducted Till Date", tax_deducted, None),
            ("Remaining Tax to Deduct", remaining_tax, "annual tax minus tax already deducted"),
        ]
        detail_rows = "".join(
            (
                "<tr>"
                f"<td><b>{frappe.utils.escape_html(label)}</b>"
                f"{f'<br><small>{frappe.utils.escape_html(note)}</small>' if note else ''}</td>"
                f"<td style=\"text-align: right;\">{frappe.utils.fmt_money(amount)}</td>"
                "</tr>"
            )
            for label, amount, note in rows
        )

        html = f"""
        <table class="table table-bordered">
            <thead>
                <tr>
                    <th colspan="2" style="background-color: var(--bg-light-gray); text-align: center;"><b>TDS Calculation Breakdown</b></th>
                </tr>
            </thead>
            <tbody>
                {detail_rows}
                <tr>
                    <td><b>Remaining Sub Periods</b><br><small>Months remaining in fiscal year</small></td>
                    <td style="text-align: right;">{remaining_months}</td>
                </tr>
                <tr style="background-color: var(--bg-light-gray);">
                    <td><b>Current Month Income Tax</b><br><small>Remaining tax divided over remaining periods</small></td>
                    <td style="text-align: right; color: var(--text-color);"><b>{frappe.utils.fmt_money(current_tax)}</b></td>
                </tr>
            </tbody>
        </table>
        """
        self.custom_tax_breakup_html = html
        self.custom_tax_calculation_data = frappe.as_json(
            {
                "cit_election": self.get("custom_cit_contribution_reference"),
                "monthly_cit": flt(self.get("custom_cit_contribution_amount")),
                "assessable_employment_income": assessable,
                "projected_retirement_contributions": contributions,
                "one_third_limit": one_third_limit,
                "annual_retirement_limit": annual_limit,
                "allowed_retirement_deduction": allowed_retirement,
                "annual_taxable_deductions": annual_deductions,
                "other_exemptions": other_exemptions,
                "non_taxable_earnings": non_taxable,
                "non_taxable_components": non_taxable_components,
                "annual_taxable_amount": annual_taxable,
                "projected_annual_tax": total_tax,
                "tax_deducted_till_date": tax_deducted,
                "current_month_tax": current_tax,
            }
        )

from nepal_hrms.custom_code.payroll.accrual_jv import (
    is_party_tracked_component,
    partition_advance_entries,
)
from hrms.payroll.doctype.payroll_entry.payroll_entry import PayrollEntry
from hrms.payroll.doctype.payroll_entry.payroll_entry import (
    show_payroll_submission_status
)
from hrms.payroll.doctype.salary_withholding.salary_withholding import link_bank_entry_in_salary_withholdings

def submit_salary_slips_for_employees(payroll_entry, salary_slips, publish_progress=True):
    if isinstance(payroll_entry, str):
        payroll_entry = frappe.get_doc("Payroll Entry", payroll_entry)

    submitted = []
    unsubmitted = []
    frappe.flags.via_payroll_entry = True
    count = 0

    if not salary_slips:
        submitted_slips_list = payroll_entry.get_sal_slip_list(ss_status=1)
        if submitted_slips_list:
            submitted = [frappe.get_doc("Salary Slip", d[0]) for d in submitted_slips_list]

    for entry in salary_slips:
        try:
            salary_slip = frappe.get_doc("Salary Slip", entry[0])
            salary_slip.submit()
            submitted.append(salary_slip)
        except Exception as e:
            frappe.log_error(
                title=f"Failed to submit {entry[0]}",
                message=traceback.format_exc()
            )
            unsubmitted.append(entry[0])

        count += 1
        if publish_progress and len(salary_slips) > 0:
            frappe.publish_progress(
                count * 100 / len(salary_slips),
                title=_("Submitting Salary Slips...")
            )

    if submitted:
        try:
            payroll_entry.make_accrual_jv_entry(submitted)
            payroll_entry.email_salary_slip(submitted)
            payroll_entry.db_set({
                "salary_slips_submitted": 1,
                "status": "Submitted",
                "error_message": ""
            })
        except Exception as e:
            err_trace = traceback.format_exc()
            frappe.log_error(
                title="Error in accrual/email step",
                message=err_trace
            )
            frappe.throw(_("Error creating Journal Entry for Payroll Entry {0}: {1}").format(payroll_entry.name, str(e)))

    show_payroll_submission_status(submitted, unsubmitted, payroll_entry)
    frappe.flags.via_payroll_entry = False


class CustomPayrollEntry(PayrollEntry):
    def autoname(self):
        """Name the entry for its BS period, e.g. "Shrawan 2083 Monthly".

        See custom_code/payroll/payroll_entry_naming.py. Falls back to the
        doctype's naming series when the dates cannot be read in BS.
        """
        from nepal_hrms.custom_code.payroll.payroll_entry_naming import name_payroll_entry

        name_payroll_entry(self)

    @frappe.whitelist()
    def fill_employee_details(self):
        """Restrict the run to one salary structure when custom_salary_structure is set.

        Stock Payroll Entry has no structure filter, so it pulls every employee in
        the company. Wages and Salary structures post to different expense
        accounts, so runs are normally kept separate.
        """
        result = super().fill_employee_details()

        structure = getattr(self, "custom_salary_structure", None)
        if not structure:
            return result

        keep = set(
            frappe.get_all(
                "Salary Structure Assignment",
                filters={
                    "salary_structure": structure,
                    "docstatus": 1,
                    "from_date": ["<=", self.end_date],
                },
                pluck="employee",
            )
        )
        filtered = [e for e in self.get("employees") if e.employee in keep]
        if not filtered:
            frappe.throw(
                _("No employees are assigned to Salary Structure {0} for this period.").format(
                    frappe.bold(structure)
                ),
                title=_("No employees found"),
            )

        self.set("employees", filtered)
        self.number_of_employees = len(filtered)
        return result

    @frappe.whitelist()
    def accrual_jv_status(self):
        """Whether an accrual JV is live, cancelled, or still owed. Drives the button."""
        from nepal_hrms.custom_code.payroll.accrual_jv import get_status

        return get_status(self)

    @frappe.whitelist()
    def create_accrual_journal_entry(self):
        """Raise the accrual JV after the original was cancelled, or never posted."""
        from nepal_hrms.custom_code.payroll.accrual_jv import create

        return create(self)

    def get_salary_component_total(
        self,
        component_type=None,
        employee_wise_accounting_enabled=False,
    ):
        """Stock's loop over the accrual rows, with two per-row decisions put back.

        HRMS 15 asked two methods about every row -- should_add_component_to_accrual_jv
        and get_advance_deduction -- and this class overrode both. HRMS 16 folded
        them into this loop (one query resolves every Employee Advance up front),
        so there is nothing left to override but the loop itself. Apart from the
        two marked lines it is stock, and should be kept in step with it.
        """
        salary_components = self.get_salary_components(component_type)
        if not salary_components:
            return None

        component_dict = {}
        advance_deductions = self.get_advance_deductions(component_type, salary_components)

        for item in salary_components:
            # ours: show-only and statistical components never reach the books
            if not self._posts_to_accrual_jv(item):
                continue

            employee_cost_centers = self.get_payroll_cost_centers_for_employee(
                item.employee, item.salary_structure
            )
            # ours: a deduction on a Receivable / Payable account needs its employee
            employee_advance = advance_deductions.get(
                item.additional_salary
            ) or self._party_only_deduction(component_type, item)

            for cost_center, percentage in employee_cost_centers.items():
                amount_against_cost_center = flt(item.amount) * percentage / 100

                if employee_advance:
                    self.add_advance_deduction_entry(
                        item, amount_against_cost_center, cost_center, employee_advance
                    )
                else:
                    key = (item.salary_component, cost_center)
                    component_dict[key] = component_dict.get(key, 0) + amount_against_cost_center

                if employee_wise_accounting_enabled:
                    self.set_employee_based_payroll_payable_entries(
                        component_type, item.employee, amount_against_cost_center
                    )

        return self.get_account(component_dict=component_dict)

    def _posts_to_accrual_jv(self, item) -> bool:
        do_not_include_in_accounts, statistical_component = frappe.get_cached_value(
            "Salary Component",
            item["salary_component"],
            ["do_not_include_in_accounts", "statistical_component"],
        ) or (0, 0)

        return not (cint(do_not_include_in_accounts) or cint(statistical_component))

    def _party_only_deduction(self, component_type: str, item) -> dict | None:
        """Send party-tracked deductions down the per-employee path.

        ERPNext refuses a Receivable/Payable journal row without a party, and
        stock HRMS only sets one for a deduction raised from an Employee
        Advance. An advance recovered through a hand-made Additional Salary
        carries no such link, so its amounts get aggregated per account with no
        employee and the accrual JV will not submit at all -- but only once
        "Process Payroll Accounting Entry based on Employee" is on, because
        that is what drops stock's party_not_required escape hatch.

        The salary slip knows whose deduction it is either way, so route those
        rows through the same per-employee path, just with no document to
        reference. That also gives the advance account a real subledger.

        Returns what stock's get_advance_deductions() holds for a linked
        advance, with no Employee Advance named and the component's own account
        (stock takes the account from the Employee Advance, and there is none).
        """
        if component_type != "deductions" or not is_party_tracked_component(
            self.company, item.salary_component
        ):
            return None

        return frappe._dict(
            additional_salary=item.additional_salary,
            employee_advance=None,
            advance_account=self.get_salary_component_account(item.salary_component),
        )

    def add_advance_deduction_entry(self, item, amount, cost_center, employee_advance) -> None:
        super().add_advance_deduction_entry(item, amount, cost_center, employee_advance)

        if not employee_advance.get("employee_advance"):
            # No Employee Advance to point at; the employee is the whole point.
            self._advance_deduction_entries[-1].update(
                {"reference_type": None, "reference_name": None}
            )

    def set_accounting_entries_for_advance_deductions(
        self,
        accounts: list,
        currencies: list,
        company_currency: str,
        accounting_dimensions: list,
        precision: int,
        payable_amount: float,
    ):
        """Stock hard-codes reference_type="Employee Advance" on every row it
        emits here, so the rows that have no advance to reference are handled
        separately -- same per-employee credit, no reference."""
        linked, unlinked = partition_advance_entries(self._advance_deduction_entries)

        self._advance_deduction_entries = linked
        try:
            payable_amount = super().set_accounting_entries_for_advance_deductions(
                accounts,
                currencies,
                company_currency,
                accounting_dimensions,
                precision,
                payable_amount,
            )
        finally:
            self._advance_deduction_entries = linked + unlinked

        for entry in unlinked:
            payable_amount = self.get_accounting_entries_and_payable_amount(
                entry.get("account"),
                entry.get("cost_center"),
                entry.get("amount"),
                currencies,
                company_currency,
                payable_amount,
                accounting_dimensions,
                precision,
                entry_type="credit",
                accounts=accounts,
                party=entry.get("employee"),
            )

        return payable_amount

    @frappe.whitelist()
    def submit_salary_slips(self):
        self.check_permission("write")
        salary_slips = self.get_sal_slip_list(ss_status=0)
        
        if not salary_slips:
            submitted_slips = self.get_sal_slip_list(ss_status=1)
            if submitted_slips:
                submit_salary_slips_for_employees(self, [], publish_progress=False)
                return

        if len(salary_slips) > 30 or frappe.flags.enqueue_payroll_entry:
            self.db_set("status", "Queued")
            frappe.enqueue(
                submit_salary_slips_for_employees,
                timeout=3000,
                payroll_entry=self,
                salary_slips=salary_slips,
                publish_progress=False,
            )
            frappe.msgprint(
                _("Salary Slip submission is queued. It may take a few minutes"),
                alert=True,
                indicator="blue",
            )
        else:
            submit_salary_slips_for_employees(self, salary_slips, publish_progress=False)

    @frappe.whitelist()
    def make_bank_entry(self, for_withheld_salaries: bool = False) -> Optional[Document]:
        """Stock's bank entry, except that a negative total is still paid out.

        Stock skips the entry unless the total is above zero. Salary slips with
        a negative net pay can be submitted here (see CustomSalarySlip.on_submit),
        so a run can net out below zero and still has to be settled.

        The per-row rule is HRMS 16's: every earning and deduction that is not
        statistical counts. HRMS 15 also set flexible benefits aside by three
        Salary Component fields that no longer exist (only_tax_impact,
        pay_against_benefit_claim, create_separate_payment_entry_against_benefit_claim);
        benefits now reach the slip as ordinary earnings or stay in the ledger.
        """
        self.check_permission("write")
        self.employee_based_payroll_payable_entries = {}
        employee_wise_accounting_enabled = frappe.db.get_single_value(
            "Payroll Settings", "process_payroll_accounting_entry_based_on_employee"
        )

        salary_slip_total = 0
        salary_details = self.get_salary_slip_details(for_withheld_salaries)

        for sd in salary_details:
            if not sd.salary_component or sd.parentfield not in ("earnings", "deductions"):
                continue

            statistical_component = frappe.db.get_value(
                "Salary Component", sd.salary_component, "statistical_component", cache=True
            )
            if statistical_component:
                continue

            if employee_wise_accounting_enabled:
                self.set_employee_based_payroll_payable_entries(
                    sd.parentfield,
                    sd.employee,
                    sd.amount,
                    sd.salary_structure,
                )

            if sd.parentfield == "earnings":
                salary_slip_total += sd.amount
            else:
                salary_slip_total -= sd.amount

        total_loan_repayment = self.process_loan_repayments_for_bank_entry(salary_details) or 0
        salary_slip_total -= total_loan_repayment

        bank_entry = None
        if salary_slip_total != 0:
            remark = "withheld salaries" if for_withheld_salaries else "salaries"
            bank_entry = self.set_accounting_entries_for_bank_entry(
                salary_slip_total, remark, employee_wise_accounting_enabled
            )
            if for_withheld_salaries:
                link_bank_entry_in_salary_withholdings(salary_details, bank_entry.name)

        else:
            frappe.msgprint(_("Total Net Pay is zero; Bank Entry will not be created."))

        return bank_entry
