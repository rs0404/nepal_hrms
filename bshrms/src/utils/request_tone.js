// The request sheets that are drawn as a timeline, the icon each one carries
// in its heading, and one steady colour per leave type / reason / type of work.

export const TIMELINE_ICONS = {
	"Leave Application": "calendar",
	"Attendance Request": "clipboard",
	"Late Entry Application": "log-in",
	"Early Exit Application": "log-out",
	"Out of Office Application": "map-pin",
	"Compensatory Leave Request": "award",
	"Shift Request": "repeat",
	"Expense Claim": "credit-card",
}

export const TIMELINE_DOCTYPES = Object.keys(TIMELINE_ICONS)

// The field whose value names what kind of request this is.
const KIND_FIELDS = {
	"Leave Application": "leave_type",
	"Attendance Request": "reason",
	"Compensatory Leave Request": "leave_type",
	"Shift Request": "shift_type",
}

export function requestKind(doctype, doc) {
	// A claim mixes expense types, so every claim shares one colour.
	if (doctype === "Expense Claim") return doctype
	return doc?.[KIND_FIELDS[doctype] || "type_of_work"] || ""
}

const TONES = [
	{ bg: "#e0f2fe", fg: "#075985" },
	{ bg: "#f3e8ff", fg: "#6b21a8" },
	{ bg: "#ccfbf1", fg: "#115e59" },
	{ bg: "#fce7f3", fg: "#9d174d" },
	{ bg: "#e0e7ff", fg: "#3730a3" },
	{ bg: "#ffedd5", fg: "#9a3412" },
]

export function toneFor(name) {
	let hash = 0
	for (const ch of String(name || "")) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
	return TONES[hash % TONES.length]
}
