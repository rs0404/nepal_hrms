import { createResource } from "frappe-ui"

// The employee's own Compensatory Leave Requests, drafts and approved alike.
export const myCompensatoryLeaves = createResource({
	url: "nepal_hrms.api.leave_application.get_my_compensatory_leave_requests",
	params: { limit: 10 },
	auto: true,
	cache: "nepal_hrms:my_compensatory_leaves",
	transform(data) {
		return (data || []).map((row) => {
			row.doctype = "Compensatory Leave Request"
			return row
		})
	},
})
