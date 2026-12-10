<template>
	<RequestRow
		icon="gift"
		tone="pink"
		:title="__(props.doc.leave_type || 'Compensatory Leave', null, 'Leave Type')"
		:subtitle="props.doc.reason || ''"
		:meta="meta"
		:note="rejectionNote"
		:status="__(status.label)"
		:statusTheme="status.theme"
		:isTeamRequest="props.isTeamRequest"
		:employee="props.doc.employee"
		:employeeName="props.doc.employee_name"
		:commentCount="Number(props.doc.comment_count) || 0"
		:cancellable="Number(props.doc.docstatus) === 0 && status.label === 'Pending'"
		doctype="Compensatory Leave Request"
		:name="props.doc.name"
		:owner="props.doc.owner"
	/>
</template>

<script setup>
import { computed, inject } from "vue"

import RequestRow from "@/components/RequestRow.vue"
import { formatDualPeriod } from "@/utils/nepali_date"
import { requestStatus } from "@/utils/request_status"

const __ = inject("$translate")

const props = defineProps({
	doc: { type: Object },
	isTeamRequest: { type: Boolean, default: false },
	workflowStateField: { type: String, required: false },
})

// The days worked, and what they earn: half a day for a half-day claim.
const meta = computed(() => [
	formatDualPeriod(props.doc.work_from_date, props.doc.work_end_date),
	Number(props.doc.half_day) ? __("½d") : "",
])

// Submitted means approved: submitting is what grants the leave.
const status = computed(() => requestStatus(props.doc, props.workflowStateField))

const rejectionNote = computed(() =>
	status.value.label === "Rejected" ? props.doc.custom_rejection_reason || "" : ""
)
</script>
