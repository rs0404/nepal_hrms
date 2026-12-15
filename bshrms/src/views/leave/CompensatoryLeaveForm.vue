<template>
	<ion-page>
		<ion-content :fullscreen="true">
			<FormView
				v-if="fields"
				doctype="Compensatory Leave Request"
				v-model="request"
				:isSubmittable="true"
				:fields="fields"
				:id="props.id"
				@validateForm="validateForm"
			>
				<template #formHeader>
					<!-- Holiday-hours pool: what there is to claim, and where it came from. -->
					<div
						v-if="!props.id && poolMode"
						class="rounded-lg bg-amber-50 ring-1 ring-amber-200 p-3 text-sm"
					>
						<div class="flex items-baseline justify-between">
							<span class="font-semibold text-amber-900">
								{{ __("{0} day(s) to claim", [pool.data.days]) }}
							</span>
							<span class="text-amber-800">
								{{ formatHours(pool.data.hours) }} {{ __("in pool") }}
							</span>
						</div>
						<div class="text-xs text-amber-800 mt-0.5">
							{{
								__("{0} of holiday work = 1 day", [formatHours(pool.data.hours_per_day)])
							}}
						</div>
						<div
							v-for="entry in pool.data.entries"
							:key="entry.attendance"
							class="flex justify-between text-xs text-gray-700 mt-1.5"
						>
							<span>{{ dayjs(entry.date).format("ddd, D MMM") }}</span>
							<span>
								{{ formatHours(entry.left) }}
								<template v-if="entry.expires">
									· {{ __("until {0}", [dayjs(entry.expires).format("D MMM")]) }}
								</template>
							</span>
						</div>
						<div v-if="pool.data.days < 0.5" class="text-xs text-amber-900 mt-2">
							{{
								__("Not enough yet: half a day needs {0}.", [
									formatHours(pool.data.hours_per_day / 2),
								])
							}}
						</div>
					</div>
				</template>
			</FormView>
		</ion-content>
	</ion-page>
</template>

<script setup>
import { IonPage, IonContent } from "@ionic/vue"
import { createResource, createListResource } from "frappe-ui"
import { ref, watch, inject, computed } from "vue"
import { useRoute } from "vue-router"

import FormView from "@/components/FormView.vue"

const employee = inject("$employee")
const dayjs = inject("$dayjs")
const route = useRoute()

const props = defineProps({
	id: { type: String, required: false },
})

// Opened from a worked holiday on the calendar: the day and the half-day flag
// come from the day sheet (it offers this only where Frappe HR will accept it).
// With the holiday-hours pool on, the dates are filled in on save instead.
const prefill = !props.id && route.query?.prefill === "1" ? route.query : {}
const day = prefill.from_date ? String(prefill.from_date) : ""
const halfDay = prefill.half_day === "1"

const request = ref(
	props.id
		? {}
		: {
				employee: employee.data?.name,
				employee_name: employee.data?.employee_name,
				department: employee.data?.department,
			}
)

const pool = createResource({
	url: "nepal_hrms.custom_code.holiday_work.get_holiday_pool",
	auto: !props.id,
	onSuccess(data) {
		if (data?.enabled) {
			if (!request.value.custom_pool_days && data.days >= 0.5) {
				request.value.custom_pool_days = String(Math.min(1, data.days))
			}
		} else if (day) {
			Object.assign(request.value, { work_from_date: day, work_end_date: day })
			if (halfDay) Object.assign(request.value, { half_day: 1, half_day_date: day })
		}
	},
})

// A new request follows the pool setting; an existing one keeps how it was made.
const poolMode = computed(() =>
	props.id ? !!request.value.custom_pool_claim : !!pool.data?.enabled
)

const HIDDEN_ON_CREATE = [
	"employee",
	"employee_name",
	"department",
	"leave_allocation",
	"amended_from",
	"status",
	"custom_rejection_reason",
	"custom_pool_claim",
	"custom_pool_hours",
	"custom_pool_details",
]
// In pool mode the server picks the holidays; the employee only says how many days.
const DATE_FIELDS = [
	"work_from_date",
	"work_end_date",
	"work_from_date_bs",
	"work_end_date_bs",
	"half_day",
	"half_day_date",
]
const POOL_FIELDS = ["custom_pool_section", "custom_pool_days", "custom_pool_column"]
// The approver decides these from Team Requests; the employee only reads them.
const DECISION_FIELDS = ["status", "custom_rejection_reason"]

const formFields = createResource({
	url: "hrms.api.get_doctype_fields",
	params: { doctype: "Compensatory Leave Request" },
	auto: true,
})

function dayOptions(maxDays) {
	const options = []
	for (let d = 0.5; d <= maxDays + 1e-9; d += 0.5) options.push(String(d))
	return options.join("\n")
}

const fields = computed(() => {
	if (!formFields.data) return null
	if (!props.id && !pool.data) return null
	const isPool = poolMode.value
	return formFields.data
		.filter((field) => props.id || !HIDDEN_ON_CREATE.includes(field.fieldname))
		.filter((field) => props.id || !(isPool ? DATE_FIELDS : POOL_FIELDS).includes(field.fieldname))
		.map((field) => {
			// Only a compensatory leave type can be claimed for a worked holiday.
			if (field.fieldname === "leave_type") {
				return { ...field, linkFilters: { is_compensatory: 1 }, reqd: 1 }
			}
			if (field.fieldname === "custom_pool_days" && !props.id && isPool) {
				return {
					...field,
					fieldtype: "Select",
					options: dayOptions(pool.data.days),
					reqd: 1,
					read_only: pool.data.days < 0.5 ? 1 : 0,
				}
			}
			if (!isPool && ["work_from_date", "work_end_date"].includes(field.fieldname)) {
				return { ...field, reqd: 1 }
			}
			if (DECISION_FIELDS.includes(field.fieldname)) {
				return { ...field, read_only: 1, reqd: 0, mandatory_depends_on: "" }
			}
			return field
		})
})

// With a single compensatory leave type, there is nothing to choose.
createListResource({
	doctype: "Leave Type",
	fields: ["name"],
	filters: { is_compensatory: 1 },
	auto: !props.id,
	onSuccess(data) {
		if (!request.value.leave_type && data?.length === 1) {
			request.value.leave_type = data[0].name
		}
	},
})

watch(
	() => request.value.employee,
	(employeeId) => {
		if (props.id && employeeId && employeeId !== employee.data.name) {
			formFields.data?.forEach((field) => (field.read_only = true))
		}
	}
)

const formatHours = (hours) => {
	const h = Number(hours) || 0
	return `${Number.isInteger(h) ? h : h.toFixed(1)} h`
}

function validateForm() {
	request.value.employee = employee.data.name
	if (!request.value.status) request.value.status = "Open"
	if (poolMode.value && request.value.custom_pool_days) {
		request.value.custom_pool_days = Number(request.value.custom_pool_days)
	}
}
</script>
