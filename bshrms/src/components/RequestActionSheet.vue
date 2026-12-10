<template>
	<div
		v-if="document?.doc"
		class="bg-white w-full flex flex-col items-center justify-center pb-5 max-h-[calc(100vh-5rem)]"
	>
		<!-- Header -->
		<div
			class="w-full flex flex-row gap-2 pt-8 pb-5 border-b justify-center items-center sticky top-0 z-[100]"
		>
			<span
				v-if="headingIcon"
				class="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg"
				:style="{ backgroundColor: headingTone.bg, color: headingTone.fg }"
			>
				<FeatherIcon :name="headingIcon" class="h-4 w-4" />
			</span>
			<span class="text-gray-900 font-bold text-lg text-center">
				{{ __(document?.doctype) }}
			</span>
			<FeatherIcon
				v-if="props.showOpenForm"
				name="external-link"
				class="h-4 w-4 text-gray-500 cursor-pointer"
				@click="openFormView"
			/>
		</div>

		<!-- Request Summary -->
		<div class="w-full p-4 overflow-auto">
			<div class="flex flex-col items-center justify-center gap-5">
				<RequestTimeline v-if="usesTimeline" :doc="timelineDoc" :doctype="props.modelValue.doctype" />
				<template v-else>
				<div
					v-for="field in fieldsWithValues"
					:key="field.fieldname"
					:class="[
						['Small Text', 'Text', 'Long Text', 'Table', 'geolocation'].includes(
							field.fieldtype
						)
							? 'flex-col'
							: ['Date', 'DateRange'].includes(field.fieldtype)
								? 'flex-row items-start justify-between gap-3'
								: 'flex-row items-center justify-between',
						'flex w-full',
					]"
				>
					<div class="text-gray-600 text-base">{{ __(field.label, null, props.modelValue?.doctype) }}</div>
					<component
						v-if="field.fieldtype === 'Table'"
						:is="field.component"
						:doc="document?.doc"
					/>
					<FormattedField
						v-else
						:value="field.value"
						:fieldtype="field.fieldtype"
						:fieldname="field.fieldname"
					/>
				</div>
				</template>

				<!-- Attachments -->
				<div
					class="flex flex-col gap-2 w-full"
					v-if="attachedFiles?.data?.length"
				>
					<div class="text-gray-600 text-base">{{ __('Attachments') }}</div>
					<ul class="w-full flex flex-col items-center gap-2">
						<li
							class="bg-gray-100 rounded p-2 w-full"
							v-for="(file, index) in attachedFiles.data"
							:key="index"
						>
							<div
								class="flex flex-row items-center justify-between text-gray-700 text-sm"
							>
								<span class="grow" @click="showFilePreview(file)">
									{{ file.file_name || file.name }}
								</span>
							</div>
						</li>
					</ul>
				</div>

				<AttendanceRequestEvidence
					v-if="isCnrOrAttendanceRequest && !usesTimeline"
					:name="props.modelValue.name"
					:doctype="props.modelValue.doctype"
				/>

				<RequestComments
					v-if="COMMENTABLE_DOCTYPES.includes(props.modelValue.doctype)"
					:doctype="props.modelValue.doctype"
					:name="props.modelValue.name"
					@count="(n) => (props.modelValue.comment_count = n)"
				/>

				<!-- Related applications (Attendance) -->
				<div
					v-if="relatedApplications?.length"
					class="flex flex-col gap-2 w-full"
				>
					<div class="text-gray-600 text-base">{{ __("Related Applications") }}</div>
					<button
						v-for="app in relatedApplications"
						:key="app.doctype + app.name"
						type="button"
						class="w-full text-left bg-blue-50 border border-blue-100 rounded-lg px-3 py-2"
						@click="openRelatedApplication(app)"
					>
						<div class="text-sm font-medium text-blue-800">
							{{ __(app.doctype) }}
						</div>
						<div class="text-xs text-blue-600 truncate">
							{{ app.name }}
							<span v-if="app.status" class="text-blue-400"> · {{ __(app.status) }}</span>
						</div>
						<div v-if="app.reason" class="mt-1 text-xs text-blue-900/80 whitespace-pre-line">
							{{ app.reason }}
						</div>
						<div
							v-if="app.rejection_reason && app.status === 'Rejected'"
							class="mt-1 text-xs text-red-700 whitespace-pre-line"
						>
							<span class="font-semibold">{{ __("Rejected") }}:</span>
							{{ app.rejection_reason }}
						</div>
					</button>
				</div>
			</div>
		</div>

		<div v-if="showDecision" class="w-full px-4 pb-3">
			<label class="block text-gray-600 text-base mb-1.5">
				{{ __("Rejection Reason") }}
			</label>
			<textarea
				v-model="rejectReason"
				rows="3"
				class="w-full border border-gray-300 rounded-lg p-3 text-sm text-gray-900 bg-gray-50 focus:outline-none focus:ring-2 focus:ring-gray-400"
				:placeholder="__('Required to reject this application')"
			/>
		</div>

		<!-- Actions -->
		<WorkflowActionSheet
			v-if="workflow?.hasWorkflow && !isCnrOrAttendanceRequest"
			:doc="document.doc"
			:workflow="workflow"
			view="actionSheet"
		/>

		<!-- Step one: decide. Nothing is final until step two, Submit. -->
		<div
			v-else-if="showDecision"
			class="w-full sticky bottom-0 border-t z-[100] p-4 bg-white"
		>
			<div class="flex w-full flex-row items-center justify-between gap-3">
				<Button
					@click="decide('Rejected')"
					class="w-full py-5"
					variant="subtle"
					theme="red"
					:loading="deciding === 'Rejected'"
					:disabled="!rejectReason.trim() || !!deciding"
				>
					<template #prefix>
						<FeatherIcon name="x" class="w-4" />
					</template>
					{{ __("Reject") }}
				</Button>
				<Button
					@click="decide('Approved')"
					class="w-full py-5"
					variant="solid"
					theme="green"
					:loading="deciding === 'Approved'"
					:disabled="!!deciding"
				>
					<template #prefix>
						<FeatherIcon name="check" class="w-4" />
					</template>
					{{ __("Approve") }}
				</Button>
			</div>
		</div>

		<!-- Step two: submit the decision, or change it while it is still a draft. -->
		<div
			v-else-if="showTeamSubmit"
			class="w-full sticky bottom-0 border-t z-[100] p-4 bg-white"
		>
			<p class="text-sm text-gray-600 mb-3 text-center">
				{{
					document.doc.status === "Approved"
						? __("Approved. Submit to make it final.")
						: __("Rejected. Submit to make it final.")
				}}
			</p>
			<div class="flex w-full flex-row items-center justify-between gap-3">
				<Button
					@click="redeciding = true"
					class="w-full py-5"
					variant="subtle"
					:disabled="submittingTeamRequest"
				>
					{{ __("Change Decision") }}
				</Button>
				<Button
					@click="submitTeamRequest"
					class="w-full py-5"
					variant="solid"
					:loading="submittingTeamRequest"
				>
					{{ __("Submit") }}
				</Button>
			</div>
		</div>

		<div
			v-else-if="
				!teamFlow &&
				props.modelValue.doctype !== 'Attendance Request' &&
				!CNR_DOCTYPES.includes(props.modelValue.doctype) &&
				!canCancelOwnLeave &&
				['Open', 'Draft'].includes(document?.doc?.[approvalField]) &&
				hasPermission('approval')
			"
			class="flex w-full flex-row items-center justify-between gap-3 sticky bottom-0 border-t z-[100] p-4 bg-white"
		>
			<Button
				@click="updateDocumentStatus({ status: 'Rejected' })"
				class="w-full py-5"
				variant="subtle"
				theme="red"
			>
				<template #prefix>
					<FeatherIcon name="x" class="w-4" />
				</template>
				{{ __("Reject") }}
			</Button>

			<Button
				@click="updateDocumentStatus({ status: 'Approved' })"
				class="w-full py-5"
				variant="solid"
				theme="green"
			>
				<template #prefix>
					<FeatherIcon name="check" class="w-4" />
				</template>
				{{ __("Approve") }}
			</Button>
		</div>

		<div
			v-else-if="canSubmitRequest"
			class="flex w-full flex-row items-center justify-between gap-3 sticky bottom-0 border-t z-[100] p-4 bg-white"
		>
			<Button
				@click="updateDocumentStatus({ docstatus: 1 })"
				class="w-full py-5"
				variant="solid"
			>
				{{ __("Submit") }}
			</Button>
		</div>

		<div
			v-else-if="document?.doc?.docstatus === 1 && hasPermission('cancel')"
			class="flex w-full flex-row items-center justify-between gap-3 sticky bottom-0 border-t z-[100] p-4 bg-white"
		>
			<Button
				@click="updateDocumentStatus({ docstatus: 2 })"
				class="w-full py-5"
				variant="subtle"
				theme="red"
			>
				<template #prefix>
					<FeatherIcon name="x" class="w-4" />
				</template>
				{{ __("Cancel") }}
			</Button>
		</div>

		<div
			v-if="canCancelOwnLeave"
			class="flex w-full flex-row items-center justify-between gap-3 sticky bottom-0 border-t z-[100] p-4 bg-white"
		>
			<Button
				@click="showCancelLeaveDialog = true"
				class="w-full py-5"
				variant="subtle"
				theme="red"
			>
				<template #prefix>
					<FeatherIcon name="x" class="w-4" />
				</template>
				{{ __("Cancel Application") }}
			</Button>
		</div>

		<Dialog v-model="showCancelLeaveDialog">
			<template #body-title>
				<h2 class="text-lg font-bold">{{ __("Cancel Leave Application") }}</h2>
			</template>
			<template #body-content>
				<p class="text-sm text-gray-600">
					{{
						__(
							"This will withdraw the application so you can submit a corrected one. This cannot be undone."
						)
					}}
				</p>
			</template>
			<template #actions>
				<div class="flex gap-2 w-full">
					<Button class="flex-1" variant="outline" @click="showCancelLeaveDialog = false">
						{{ __("Keep") }}
					</Button>
					<Button
						class="flex-1"
						variant="solid"
						theme="red"
						:loading="cancellingOwnLeave"
						@click="cancelOwnLeaveApplication"
					>
						{{ __("Cancel Application") }}
					</Button>
				</div>
			</template>
		</Dialog>

		<!-- File Preview Modal -->
		<ion-modal
			ref="modal"
			:is-open="showPreviewModal"
			@didDismiss="showPreviewModal = false"
		>
			<FilePreviewModal :file="selectedFile" />
		</ion-modal>
	</div>
</template>

<script setup>
import { computed, inject, ref, defineAsyncComponent, onMounted, watch } from "vue"
import { IonModal, modalController } from "@ionic/vue"
import { useRouter } from "vue-router"
import {
	toast,
	createDocumentResource,
	createResource,
	FeatherIcon,
	Dialog,
	Button,
	call,
} from "frappe-ui"

import FormattedField from "@/components/FormattedField.vue"
import FilePreviewModal from "@/components/FilePreviewModal.vue"
import WorkflowActionSheet from "@/components/WorkflowActionSheet.vue"
import AttendanceRequestEvidence from "@/components/AttendanceRequestEvidence.vue"
import RequestComments from "@/components/RequestComments.vue"
import RequestTimeline from "@/components/RequestTimeline.vue"

import { getCompanyCurrency } from "@/data/currencies"
import { formatCurrency } from "@/utils/formatters"

import useWorkflow from "@/composables/workflow"
import { myLeaves, leaveBalance } from "@/data/leaves"
import { isAwaitingSubmit, isFinalDraft } from "@/utils/request_status"
import { doctypeRouteName } from "@/utils/route_names"
import { TIMELINE_DOCTYPES, TIMELINE_ICONS, requestKind, toneFor } from "@/utils/request_tone"

const __ = inject("$translate")
const employee = inject("$employee")

const props = defineProps({
	fields: {
		type: Array,
		required: true,
	},
	showOpenForm: {
		type: Boolean,
		default: true,
	},
	modelValue: {
		type: Object,
		required: true,
	},
})
const router = useRouter()

const relatedApplications = ref([])

let showPreviewModal = ref(false)
let selectedFile = ref({})
let workflow = ref(null)
const rejectReason = ref("")
const showCancelLeaveDialog = ref(false)
const cancellingOwnLeave = ref(false)
const redeciding = ref(false)
const deciding = ref("")
const submittingTeamRequest = ref(false)

function showFilePreview(fileObj) {
	selectedFile.value = fileObj
	showPreviewModal.value = true
}

const document = createDocumentResource({
	doctype: props.modelValue.doctype,
	name: props.modelValue.name,
	auto: true,
	onSuccess(doc) {
		attachedFiles.reload()
		loadRelatedApplications()
	},
})

async function loadRelatedApplications() {
	relatedApplications.value = []
	if (props.modelValue?.doctype !== "Attendance") return
	try {
		const data = await call("nepal_hrms.api.attendance_calendar.get_attendance_related_applications", {
			attendance: props.modelValue.name,
			employee: props.modelValue.employee || document.doc?.employee,
			attendance_date:
				props.modelValue.attendance_date || document.doc?.attendance_date,
		})
		relatedApplications.value = data?.links || []
	} catch (e) {
		console.warn("related applications load failed", e)
	}
}

function openRelatedApplication(app) {
	const routeName =
		app.route_name || doctypeRouteName(app.doctype, "DetailView")
	modalController.dismiss()
	router.push({ name: routeName, params: { id: app.name } })
}

const attachedFiles = createResource({
	url: "hrms.api.get_attachments",
	params: {
		dt: props.modelValue.doctype,
		dn: props.modelValue.name,
	},
})

const docPermissions = createResource({
	url: "frappe.client.get_doc_permissions",
	params: { doctype: props.modelValue.doctype, docname: props.modelValue.name },
	auto: true,
})

const permittedWriteFields = createResource({
	url: "hrms.api.get_permitted_fields_for_write",
	params: { doctype: props.modelValue.doctype },
	auto: true,
})

const CNR_DOCTYPES = [
	"Late Entry Application",
	"Early Exit Application",
	"Out of Office Application",
]

const canApproveCnr = createResource({
	url: "nepal_hrms.api.cnr_applications.can_approve_cnr_application",
	makeParams: () => ({
		employee: document.doc?.employee || props.modelValue.employee,
	}),
})

// Same list as nepal_hrms.api.request_comments.COMMENTABLE.
const COMMENTABLE_DOCTYPES = [
	"Leave Application",
	"Attendance Request",
	"Shift Request",
	"Compensatory Leave Request",
	"Expense Claim",
	...CNR_DOCTYPES,
]

// Decided in two steps (Approve / Reject, then Submit) through team_requests,
// which checks the approver chain itself. Expense Claims, and doctypes running
// a workflow, keep their own flow.
const TEAM_DOCTYPES = [
	"Leave Application",
	"Attendance Request",
	"Shift Request",
	"Compensatory Leave Request",
	...CNR_DOCTYPES,
]

const teamFlow = computed(() => {
	if (!TEAM_DOCTYPES.includes(props.modelValue.doctype)) return false
	return isCnrOrAttendanceRequest.value || !workflow.value?.hasWorkflow
})

const canDecide = createResource({
	url: "nepal_hrms.api.team_requests.can_decide_team_request",
	makeParams: () => ({ doctype: props.modelValue.doctype, name: props.modelValue.name }),
})

watch(
	() => document.doc?.employee || props.modelValue.employee,
	(employee) => {
		if (employee && CNR_DOCTYPES.includes(props.modelValue.doctype)) {
			canApproveCnr.reload()
		}
		if (employee && TEAM_DOCTYPES.includes(props.modelValue.doctype)) {
			canDecide.reload()
		}
	},
	{ immediate: true }
)

const showDecision = computed(() => {
	if (!teamFlow.value || document?.doc?.docstatus !== 0 || !canDecide.data) return false
	const undecided = !["Approved", "Rejected", "Cancelled"].includes(document.doc.status)
	return undecided || (redeciding.value && isAwaitingSubmit(teamDoc.value))
})

const showTeamSubmit = computed(() => {
	if (!teamFlow.value || !canDecide.data) return false
	return isAwaitingSubmit(teamDoc.value)
})

const teamDoc = computed(() => ({ ...(document?.doc || {}), doctype: props.modelValue.doctype }))

function errorToast(error, fallback) {
	toast({
		title: __("Error"),
		text: error?.messages?.join?.(" ") || error?.message || fallback,
		icon: "alert-circle",
		position: "bottom-center",
		iconClasses: "text-red-500",
	})
}

// No success toast here: it would sit over the Submit button this step is
// meant to reveal. The status on the sheet changes instead.
async function decide(status) {
	if (status === "Rejected" && !rejectReason.value.trim()) {
		errorToast(null, __("Please enter a rejection reason"))
		return
	}
	deciding.value = status
	try {
		await call("nepal_hrms.api.team_requests.decide_team_request", {
			doctype: props.modelValue.doctype,
			name: props.modelValue.name,
			status,
			rejection_reason: status === "Rejected" ? rejectReason.value.trim() : null,
		})
		rejectReason.value = ""
		redeciding.value = false
		await document.reload()
		// A rejected Attendance Request is final as it is; there is nothing to submit.
		if (isFinalDraft(teamDoc.value)) {
			toast({
				title: __("Success"),
				text: __("Rejected successfully!"),
				icon: "check-circle",
				position: "bottom-center",
				iconClasses: "text-green-500",
			})
			modalController.dismiss()
		}
	} catch (error) {
		errorToast(error, status === "Approved" ? __("Approval failed!") : __("Rejection failed!"))
	} finally {
		deciding.value = ""
	}
}

async function submitTeamRequest() {
	submittingTeamRequest.value = true
	try {
		await call("nepal_hrms.api.team_requests.submit_team_request", {
			doctype: props.modelValue.doctype,
			name: props.modelValue.name,
		})
		toast({
			title: __("Success"),
			text: __("Document submitted successfully!"),
			icon: "check-circle",
			position: "bottom-center",
			iconClasses: "text-green-500",
		})
		modalController.dismiss()
	} catch (error) {
		errorToast(error, __("Document submission failed!"))
	} finally {
		submittingTeamRequest.value = false
	}
}

const canCancelOwnLeave = computed(() => {
	if (props.modelValue.doctype !== "Leave Application") return false
	if (document?.doc?.docstatus !== 0) return false
	const status = document?.doc?.status || "Open"
	if (status !== "Open") return false
	const leaveEmployee = document?.doc?.employee || props.modelValue.employee
	return !!leaveEmployee && leaveEmployee === employee?.data?.name
})

async function cancelOwnLeaveApplication() {
	cancellingOwnLeave.value = true
	try {
		await call("nepal_hrms.api.leave_application.cancel_own_leave_application", {
			name: props.modelValue.name,
		})
		showCancelLeaveDialog.value = false
		myLeaves.reload()
		leaveBalance.reload()
		toast({
			title: __("Success"),
			text: __("Leave application cancelled. You can submit a new one."),
			icon: "check-circle",
			position: "bottom-center",
			iconClasses: "text-green-500",
		})
		modalController.dismiss()
	} catch (error) {
		toast({
			title: __("Error"),
			text:
				error.messages?.join?.(" ") ||
				error.message ||
				__("Could not cancel the leave application"),
			icon: "alert-circle",
			position: "bottom-center",
			iconClasses: "text-red-500",
		})
	} finally {
		cancellingOwnLeave.value = false
	}
}

// Leaves, attendance requests and the late entry / early exit / out of office
// applications are drawn as a timeline (the day, applied, decision), not rows.
const usesTimeline = computed(() => TIMELINE_DOCTYPES.includes(props.modelValue.doctype))
const timelineDoc = computed(() => ({ ...(props.modelValue || {}), ...(document?.doc || {}) }))
const headingIcon = computed(() => TIMELINE_ICONS[props.modelValue.doctype])
const headingTone = computed(() =>
	toneFor(requestKind(props.modelValue.doctype, timelineDoc.value))
)

const isCnrOrAttendanceRequest = computed(() => {
	return (
		CNR_DOCTYPES.includes(props.modelValue.doctype) ||
		props.modelValue.doctype === "Attendance Request"
	)
})

const canSubmitRequest = computed(() => {
	if (teamFlow.value) return false
	if (document?.doc?.docstatus !== 0 || !hasPermission("submit")) return false
	if (props.modelValue.doctype === "Attendance Request") {
		const status = document?.doc?.status || "Open"
		return ["Open", "Approved"].includes(status)
	}
	return ["Approved", "Rejected"].includes(document?.doc?.[approvalField.value])
})

function hasPermission(action) {
	const isCnr = CNR_DOCTYPES.includes(props.modelValue.doctype)
	if (action === "approval") {
		const canWriteStatus = permittedWriteFields.data?.includes(approvalField.value)
		if (isCnr) return !!canApproveCnr.data && canWriteStatus
		return canWriteStatus
	}
	const allowed = docPermissions.data?.permissions[action]
	if (isCnr && (action === "submit" || action === "cancel")) {
		return !!canApproveCnr.data && allowed
	}
	return allowed
}

const currency = computed(() => {
	let docCurrency = document?.doc?.currency

	if (!docCurrency && document?.doc?.company) {
		docCurrency = getCompanyCurrency(document?.doc?.company)
	}
	return docCurrency
})

const fieldsWithValues = computed(() => {
	return props.fields.filter((field) => {
		if (
			field.fieldname === "custom_rejection_reason" &&
			document?.doc?.status !== "Rejected"
		) {
			return false
		}

		const doc = { ...(props.modelValue || {}), ...(document?.doc || {}) }

		if (field.fieldtype === "Currency") {
			field.value = formatCurrency(doc[field.fieldname], currency.value)
		} else if (field.fieldtype === "Table") {
			// dynamically loading child table component as per config
			// does not work with @ alias due to vite's import analysis
			field.component = defineAsyncComponent(() =>
				import(`../components/${field.componentName}.vue`)
			)
			field.value = doc[field.fieldname]
		} else if (field.fieldtype === "DateRange") {
			field.value = {
				from: doc[field.fromField] || "",
				to: doc[field.toField] || "",
			}
		} else {
			field.value = doc[field.fieldname]
			if (
				field.fieldname === "status" &&
				field.value === "Draft" &&
				CNR_DOCTYPES.includes(props.modelValue.doctype)
			) {
				field.value = "Waiting for Approval"
			}
		}

		if (field.fieldtype === "DateRange") {
			return !!(field.value?.from || field.value?.to)
		}
		return field.value
	})
})

const approvalField = computed(() => {
	return props.modelValue.doctype === "Expense Claim"
		? "approval_status"
		: "status"
})

const getSuccessMessage = ({ status = "", docstatus = 0 }) => {
	if (status) {
		return __("{0} successfully!", [__(status)])
	} else if (docstatus) {
		return __("Document {0} successfully!", [
			docstatus === 1 ? __("submitted") : __("cancelled")]
		)
	}
}

const getFailureMessage = ({ status = "", docstatus = 0 }) => {
	if (status) {
		return __("{0} failed!", [status === __("Approved") ? __("Approval") : __("Rejection")])
	} else if (docstatus) {
		return __('Document {0} failed!', [docstatus === 1 ? __("submission") : __("cancellation")])
	}
}

const updateDocumentStatus = ({ status = "", docstatus = 0 }) => {
	let updateValues = {}

	if (status) updateValues[approvalField.value] = status
	if (docstatus) updateValues.docstatus = docstatus

	document.setValue.submit(
		{ ...updateValues },
		{
			onSuccess() {
				// The first step (Approve / Reject) shows no toast: it would cover
				// the Submit button it has just revealed.
				if (!docstatus) return
				modalController.dismiss()

				toast({
					title: __("Success"),
					text: getSuccessMessage({ status, docstatus }),
					icon: "check-circle",
					position: "bottom-center",
					iconClasses: "text-green-500",
				})
			},
			onError() {
				toast({
					title: __("Error"),
					text: getFailureMessage({ status, docstatus }),
					icon: "alert-circle",
					position: "bottom-center",
					iconClasses: "text-red-500",
				})
			},
		}
	)
}

const openFormView = () => {
	modalController.dismiss()
	router.push({
		name: doctypeRouteName(props.modelValue.doctype, "DetailView"),
		params: { id: props.modelValue.name },
	})
}

onMounted(() => {
	workflow.value = useWorkflow(props.modelValue.doctype)
})
</script>

<style scoped>
ion-modal {
	--height: 100%;
}
</style>
