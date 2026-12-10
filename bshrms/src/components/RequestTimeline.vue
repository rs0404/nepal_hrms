<template>
	<div class="flex w-full flex-col gap-4">
		<!-- Who, and where the request stands -->
		<div class="flex items-center justify-between gap-3">
			<div class="flex min-w-0 flex-col gap-0.5">
				<EmployeeAvatar :employeeID="doc.employee" :showLabel="true" />
				<span class="text-xs text-gray-500">{{ doc.name }}</span>
			</div>
			<Badge variant="outline" :theme="status.theme" :label="__(status.label)" size="md" />
		</div>

		<!-- What kind of request it is, the first thing an approver looks for -->
		<div
			class="flex items-center justify-between gap-3 rounded-xl px-3.5 py-3"
			:style="{ backgroundColor: tone.bg, color: tone.fg }"
		>
			<div class="flex min-w-0 flex-col gap-0.5">
				<span class="text-xs font-medium">{{ kindLabel }}</span>
				<span class="text-lg font-semibold leading-tight">{{ kindText }}</span>
			</div>
			<span
				v-if="pill"
				class="shrink-0 rounded-full bg-white px-3 py-1.5 text-sm font-semibold"
			>
				{{ pill }}
			</span>
		</div>

		<div class="flex flex-col">
			<!-- The day or period the request is about -->
			<div class="flex gap-2.5">
				<div class="flex w-8 shrink-0 flex-col items-center">
					<div class="flex h-8 w-8 items-center justify-center rounded-full bg-blue-700 text-white">
						<FeatherIcon name="calendar" class="h-4 w-4" />
					</div>
					<div class="w-0.5 flex-1 bg-blue-200"></div>
				</div>
				<div class="mb-3 flex min-w-0 flex-1 flex-col gap-1 rounded-xl bg-blue-50 p-3">
					<div class="flex items-center justify-between gap-2">
						<span class="text-xs font-medium text-blue-800">{{ dayLabel }}</span>
						<span class="rounded-full bg-white px-2 py-0.5 text-xs font-medium text-blue-800">
							{{ dayOffset }}
						</span>
					</div>
					<span class="text-base font-semibold text-gray-900">{{ dayBs }}</span>
					<span class="text-sm text-gray-600">{{ dayAd }}</span>
					<span v-if="halfDayNote" class="text-sm text-gray-600">{{ halfDayNote }}</span>
					<div
						v-for="fact in facts"
						:key="fact.label"
						class="flex items-baseline justify-between gap-2 text-sm"
					>
						<span class="text-gray-600">{{ fact.label }}</span>
						<span class="text-right font-semibold text-gray-900">{{ fact.value }}</span>
					</div>
					<div v-if="isExpense" class="-mt-3">
						<ExpenseItems :doc="doc" />
					</div>
					<div v-if="hasEvidence" class="mt-1.5 border-t border-blue-200 pt-2">
						<AttendanceRequestEvidence
							:name="doc.name"
							:doctype="doctype"
							:embedded="true"
						/>
					</div>
				</div>
			</div>

			<!-- Applied -->
			<div class="flex gap-2.5">
				<div class="flex w-8 shrink-0 flex-col items-center">
					<div class="flex h-8 w-8 items-center justify-center rounded-full bg-gray-900 text-white">
						<FeatherIcon name="send" class="h-4 w-4" />
					</div>
					<div class="w-0.5 flex-1 bg-gray-300"></div>
				</div>
				<div class="mb-3 flex min-w-0 flex-1 flex-col gap-1 rounded-xl border border-gray-200 p-3">
					<div class="flex items-center justify-between gap-2">
						<span class="text-xs font-medium text-gray-600">
							{{ isLeave || isExpense ? __("Applied (Posting Date)") : __("Applied") }}
						</span>
						<span
							v-if="appliedOn"
							class="rounded-full bg-gray-100 px-2 py-0.5 text-xs font-medium text-gray-700"
						>
							{{ formatDaysFromToday(appliedOn) }}
						</span>
					</div>
					<template v-if="appliedOn">
						<span class="text-base font-semibold text-gray-900">
							{{ formatNepaliDate(appliedOn) }}
						</span>
						<span class="text-sm text-gray-600">
							{{ dayjs(appliedOn).format("dddd, D MMM YYYY") }}
						</span>
						<span
							v-if="gap"
							class="mt-1 self-start rounded-full px-2.5 py-0.5 text-xs font-medium"
							:class="gap.class"
						>
							{{ gap.label }}
						</span>
					</template>
					<span v-else class="text-base text-gray-600">-</span>
				</div>
			</div>

			<!-- Decision -->
			<div class="flex gap-2.5">
				<div class="flex w-8 shrink-0 flex-col items-center">
					<div
						class="flex h-7 w-7 items-center justify-center rounded-full border-2 bg-white"
						:class="decision.ring"
					>
						<FeatherIcon :name="decision.icon" class="h-3.5 w-3.5" />
					</div>
				</div>
				<div class="flex min-w-0 flex-1 flex-col gap-1 rounded-xl p-3" :class="decision.card">
					<span class="text-xs font-medium">{{ __("Decision") }}</span>
					<span class="text-base font-semibold">{{ decision.label }}</span>
					<span v-if="doc.leave_approver_name" class="text-sm">
						{{ __("Approver: {0}", [doc.leave_approver_name]) }}
					</span>
					<div
						v-if="decisionStatus === 'Rejected' && doc.custom_rejection_reason"
						class="mt-1.5 flex flex-col gap-0.5 rounded-lg bg-white p-2.5 text-gray-900"
					>
						<span class="text-xs text-gray-600">{{ __("Rejection Reason") }}</span>
						<span class="whitespace-pre-line text-sm">{{ doc.custom_rejection_reason }}</span>
					</div>
					<span v-if="isExpense && Number(doc.docstatus) === 1 && doc.status" class="text-sm">
						{{ __("Payment: {0}", [__(doc.status)]) }}
					</span>
					<span v-else-if="decisionStatus === 'Rejected' && isLeave" class="text-sm">
						{{ __("The rejection reason is in the comments below.") }}
					</span>
				</div>
			</div>
		</div>

		<div v-if="isLeave" class="flex items-baseline justify-between gap-3">
			<span class="text-base text-gray-600">{{ __("Leave Balance") }}</span>
			<span class="text-base text-gray-900">
				<span class="font-semibold">{{ doc.leave_balance ?? "-" }}</span>
				<span v-if="balanceAfter !== null" class="text-gray-600">
					{{ " " + __("→ {0} if approved", [balanceAfter]) }}
				</span>
			</span>
		</div>

		<div
			v-for="row in amounts"
			:key="row.label"
			class="flex items-baseline justify-between gap-3"
		>
			<span class="text-base text-gray-600">{{ row.label }}</span>
			<span class="text-base text-gray-900" :class="row.strong ? 'font-semibold' : ''">
				{{ row.value }}
			</span>
		</div>

		<div v-if="reasonText" class="flex flex-col">
			<span class="text-base text-gray-600">{{ reasonLabel }}</span>
			<div class="mt-2 whitespace-pre-line rounded bg-gray-100 p-3 text-base text-gray-900">
				{{ reasonText }}
			</div>
		</div>
	</div>
</template>

<script setup>
import { computed, inject } from "vue"
import { Badge, FeatherIcon } from "frappe-ui"

import AttendanceRequestEvidence from "@/components/AttendanceRequestEvidence.vue"
import EmployeeAvatar from "@/components/EmployeeAvatar.vue"
import ExpenseItems from "@/components/ExpenseItems.vue"
import { getCompanyCurrency } from "@/data/currencies"
import { formatCurrency } from "@/utils/formatters"
import { formatNepaliDate, formatNepaliPeriod, formatDaysFromToday } from "@/utils/nepali_date"
import { requestStatus } from "@/utils/request_status"
import { requestKind, toneFor } from "@/utils/request_tone"

const __ = inject("$translate")
const dayjs = inject("$dayjs")

// One timeline (the day, applied, decision) for a Leave Application, an
// Attendance Request and the Late Entry / Early Exit / Out of Office
// applications, a Compensatory Leave Request and a Shift Request. Only what
// sits inside each step differs.
const props = defineProps({
	doc: { type: Object, required: true },
	doctype: { type: String, default: "Leave Application" },
})

const isLeave = computed(() => props.doctype === "Leave Application")
const isAttendanceRequest = computed(() => props.doctype === "Attendance Request")
const isCompensatory = computed(() => props.doctype === "Compensatory Leave Request")
const isShift = computed(() => props.doctype === "Shift Request")

const isExpense = computed(() => props.doctype === "Expense Claim")

// A shift request is about days still to come, and an expense claim is about
// money, not attendance.
const hasEvidence = computed(() => !isShift.value && !isExpense.value)

const currency = computed(() => props.doc.currency || getCompanyCurrency(props.doc.company))
const money = (value) => formatCurrency(value || 0, currency.value)

// An expense claim is decided on approval_status; status is about payment.
const decisionStatus = computed(() =>
	isExpense.value ? props.doc.approval_status : props.doc.status
)

const status = computed(() =>
	requestStatus({ ...props.doc, status: decisionStatus.value, doctype: props.doctype })
)

const kind = computed(() => requestKind(props.doctype, props.doc))
const tone = computed(() => toneFor(kind.value))
const kindText = computed(() => {
	if (isExpense.value) return money(props.doc.total_claimed_amount)
	return kind.value ? __(kind.value) : "-"
})
const kindLabel = computed(() => {
	if (isExpense.value) return __("Total Claimed")
	if (isLeave.value || isCompensatory.value) return __("Leave Type")
	if (isShift.value) return __("Shift Type")
	if (isAttendanceRequest.value) return __("Reason")
	return __("Type of Work")
})

// The days the expenses were made on, earliest to latest.
const expenseDates = computed(() =>
	(props.doc.expenses || [])
		.map((row) => row.expense_date)
		.filter(Boolean)
		.sort()
)

const fromDate = computed(() => {
	if (isExpense.value) return expenseDates.value[0] || props.doc.posting_date
	return props.doc.from_date || props.doc.work_from_date || props.doc.attendance_date
})
const toDate = computed(() => {
	if (isExpense.value) return expenseDates.value.at(-1) || props.doc.posting_date
	return (
		props.doc.to_date || props.doc.work_end_date || props.doc.attendance_date || fromDate.value
	)
})

function dayDiff(a, b) {
	return dayjs(String(a).slice(0, 10)).diff(dayjs(String(b).slice(0, 10)), "day")
}

function clock(value) {
	const match = String(value || "").match(/(\d{1,2}):(\d{2})/)
	if (!match) return ""
	const hours = Number(match[1])
	return `${hours % 12 || 12}:${match[2]} ${hours >= 12 ? "PM" : "AM"}`
}

function minutesOf(value) {
	const match = String(value || "").match(/(\d{1,2}):(\d{2})/)
	return match ? Number(match[1]) * 60 + Number(match[2]) : null
}

function span(from, to) {
	const a = minutesOf(from)
	const b = minutesOf(to)
	if (a === null || b === null || b <= a) return ""
	const hours = Math.floor((b - a) / 60)
	const mins = (b - a) % 60
	return [hours ? __("{0} h", [hours]) : "", mins ? __("{0} min", [mins]) : ""]
		.filter(Boolean)
		.join(" ")
}

const isRange = computed(
	() => fromDate.value && toDate.value && dayDiff(toDate.value, fromDate.value) > 0
)

function daysLabel(days) {
	return days === 1 ? __("1 day") : __("{0} days", [days])
}

// The short fact beside the type: how long, or the time that matters.
const pill = computed(() => {
	const doc = props.doc
	if (isExpense.value) {
		const count = (doc.expenses || []).length
		return count === 1 ? __("1 item") : __("{0} items", [count])
	}
	if (isLeave.value) {
		if (Number(doc.half_day) && !isRange.value) return __("Half day")
		return daysLabel(Number(doc.total_leave_days) || 0)
	}
	if (isShift.value && !doc.to_date) return __("Ongoing")
	if (isAttendanceRequest.value || isCompensatory.value || isShift.value) {
		if (Number(doc.half_day) && !isRange.value) return __("Half day")
		return fromDate.value ? daysLabel(dayDiff(toDate.value, fromDate.value) + 1) : ""
	}
	if (props.doctype === "Late Entry Application") {
		const time = clock(doc.late_entry_time || doc.estimated_late_entry_time)
		return time ? __("In at {0}", [time]) : ""
	}
	if (props.doctype === "Early Exit Application") {
		const time = clock(doc.early_exit_time)
		return time ? __("Out at {0}", [time]) : ""
	}
	return span(doc.from_time, doc.to_time) || span(doc.estimated_from_time, doc.estimated_to_time)
})

const dayLabel = computed(() => {
	if (isLeave.value) return isRange.value ? __("Leave Period") : __("Leave Day")
	if (isCompensatory.value) return __("Worked On")
	if (isExpense.value) return isRange.value ? __("Expense Dates") : __("Expense Date")
	if (isShift.value) return isRange.value ? __("Shift Dates") : __("Shift Starts")
	return isRange.value ? __("Attendance Days") : __("Attendance Day")
})

const dayBs = computed(() => {
	if (!fromDate.value) return "-"
	return isRange.value
		? formatNepaliPeriod(fromDate.value, toDate.value)
		: formatNepaliDate(fromDate.value)
})

const dayAd = computed(() => {
	if (!fromDate.value) return ""
	if (!isRange.value) return dayjs(fromDate.value).format("dddd, D MMM YYYY")
	return `${dayjs(fromDate.value).format("ddd, D MMM")} – ${dayjs(toDate.value).format("ddd, D MMM YYYY")}`
})

const dayOffset = computed(() => {
	const from = formatDaysFromToday(fromDate.value)
	if (!isRange.value) return from
	const to = formatDaysFromToday(toDate.value)
	return from === to ? from : `${from} – ${to}`
})

const halfDayNote = computed(() => {
	if (!Number(props.doc.half_day)) return ""
	const parts = [__("Half day")]
	if (isRange.value && props.doc.half_day_date) parts.push(formatNepaliDate(props.doc.half_day_date))
	if (props.doc.custom_half_day_session) parts.push(__(props.doc.custom_half_day_session))
	return parts.join(" · ")
})

function range(from, to) {
	const a = clock(from)
	const b = clock(to)
	return a && b ? `${a} – ${b}` : a || b
}

// What the request claims, shown above what the check-ins say.
const facts = computed(() => {
	const doc = props.doc
	const rows = []
	const add = (label, value) => value && rows.push({ label, value })
	if (isCompensatory.value) {
		add(__("Leave Allocation"), doc.leave_allocation)
	} else if (isShift.value) {
		if (!doc.to_date) add(__("Until"), __("Ongoing"))
		add(__("Approver"), doc.approver)
	} else if (isAttendanceRequest.value) {
		add(__("Shift"), doc.shift)
		if (Number(doc.include_holidays)) add(__("Holidays"), __("Included"))
	} else if (props.doctype === "Late Entry Application") {
		add(__("Estimated Arrival"), clock(doc.estimated_late_entry_time))
		add(__("Actual Check-in"), clock(doc.late_entry_time))
	} else if (props.doctype === "Early Exit Application") {
		add(__("Early Exit Time"), clock(doc.early_exit_time))
	} else if (props.doctype === "Out of Office Application") {
		add(__("Estimated"), range(doc.estimated_from_time, doc.estimated_to_time))
		add(__("Actual"), range(doc.from_time, doc.to_time) || __("Not recorded"))
	}
	return rows
})

// A leave carries its own posting date; the others were applied when created.
const appliedOn = computed(() => {
	const value = isLeave.value || isExpense.value ? props.doc.posting_date : props.doc.creation
	return value ? String(value).slice(0, 10) : ""
})

// How far ahead of the day (or after it) the request was made.
const gap = computed(() => {
	if (!appliedOn.value || !fromDate.value) return null
	const diff = dayDiff(fromDate.value, appliedOn.value)
	if (isExpense.value) {
		// Claims always follow the spend; say how long after the last expense.
		const late = dayDiff(appliedOn.value, toDate.value)
		let label = __("Same day as the expense")
		if (late === 1) label = __("1 day after the expense")
		else if (late > 1) label = __("{0} days after the last expense", [late])
		else if (late < 0) return null
		return { label, class: "bg-gray-100 text-gray-700" }
	}
	if (diff === 0) {
		return {
			label: isLeave.value ? __("Same day as the leave") : __("Same day"),
			class: "bg-gray-100 text-gray-700",
		}
	}
	const n = Math.abs(diff)
	if (diff > 0) {
		let label
		if (isLeave.value) {
			label = n === 1 ? __("1 day before the leave") : __("{0} days before the leave", [n])
		} else if (isShift.value) {
			label =
				n === 1 ? __("1 day before the shift starts") : __("{0} days before the shift starts", [n])
		} else if (isCompensatory.value) {
			label = n === 1 ? __("1 day before the work day") : __("{0} days before the work day", [n])
		} else {
			label =
				n === 1
					? __("1 day before the attendance day")
					: __("{0} days before the attendance day", [n])
		}
		return { label, class: "bg-green-100 text-green-800" }
	}
	let label
	if (isLeave.value) {
		label =
			n === 1 ? __("1 day after the leave started") : __("{0} days after the leave started", [n])
	} else if (isShift.value) {
		label =
			n === 1 ? __("1 day after the shift started") : __("{0} days after the shift started", [n])
	} else if (isCompensatory.value) {
		label = n === 1 ? __("1 day after the work day") : __("{0} days after the work day", [n])
	} else {
		label =
			n === 1
				? __("1 day after the attendance day")
				: __("{0} days after the attendance day", [n])
	}
	return { label, class: "bg-amber-100 text-amber-800" }
})

const decision = computed(() => {
	const s = decisionStatus.value
	if (s === "Approved") {
		return {
			label: __(status.value.label),
			icon: "check",
			ring: "border-green-700 text-green-700",
			card: "bg-green-50 text-green-800",
		}
	}
	if (s === "Rejected") {
		return {
			label: __(status.value.label),
			icon: "x",
			ring: "border-red-700 text-red-700",
			card: "bg-red-50 text-red-800",
		}
	}
	if (s === "Cancelled" || Number(props.doc.docstatus) === 2) {
		return {
			label: __("Cancelled"),
			icon: "slash",
			ring: "border-gray-500 text-gray-600",
			card: "bg-gray-100 text-gray-700",
		}
	}
	return {
		label: __("Waiting for a decision"),
		icon: "clock",
		ring: "border-amber-700 text-amber-700",
		card: "bg-amber-50 text-amber-800",
	}
})

const balanceAfter = computed(() => {
	if (["Approved", "Rejected", "Cancelled"].includes(props.doc.status)) return null
	const balance = Number(props.doc.leave_balance)
	const days = Number(props.doc.total_leave_days)
	if (!Number.isFinite(balance) || !days || balance - days < 0) return null
	return Math.round((balance - days) * 100) / 100
})

// The money lines under the timeline; zero deductions are left out.
const amounts = computed(() => {
	if (!isExpense.value) return []
	const doc = props.doc
	const rows = [{ label: __("Total Sanctioned Amount"), value: money(doc.total_sanctioned_amount) }]
	if (Number(doc.total_taxes_and_charges)) {
		rows.push({ label: __("Total Taxes and Charges"), value: money(doc.total_taxes_and_charges) })
	}
	if (Number(doc.total_advance_amount)) {
		rows.push({ label: __("Total Advance Amount"), value: money(doc.total_advance_amount) })
	}
	rows.push({ label: __("Grand Total"), value: money(doc.grand_total), strong: true })
	return rows
})

const reasonLabel = computed(() => {
	if (isExpense.value) return __("Remarks")
	return isAttendanceRequest.value ? __("Explanation") : __("Reason")
})
const reasonText = computed(() => {
	if (isLeave.value) return props.doc.description
	if (isAttendanceRequest.value) return props.doc.explanation
	if (isShift.value) return ""
	if (isExpense.value) return props.doc.remark
	return props.doc.reason
})
</script>
