// ABOUTME: Coordinates synthetic visit selection, SOAP citations and explicit clinician actions.
// ABOUTME: Renders the server's revision, claim outcome and independent Guardian state.
"use strict";
const El = (id) => document.getElementById(id);
const Escape = (s) => String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const DateLabel = (s) => new Date(s + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
const TimeLabel = (r) => r.recordedOn ? "Edit" : r.speaker == "Chart" ? "EHR" : new Date(r.startMs).toISOString().slice(14, 19);
const Names = ["Prepare", "Review note", "Billing", "Outcome"];
const Reasons = {
    openRouterKeyMissing: "Set OPENROUTER_API_KEY in the local .env file to use OpenRouter.",
    openRouterRejected: "OpenRouter rejected the request. Check the API key and model access. The visit is unchanged.",
    openRouterUnavailable: "OpenRouter is unavailable. Try later or choose a local draft.",
    localModelUnavailable: "Ollama is unavailable. Start the local server and try again. The visit was not changed.",
    modelDigestMismatch: "The pinned Llama 3.2 model is unavailable. Check your local installation.",
    invalidModelResponse: "The model response was incomplete or invalid. The previous revision is unchanged.",
    modelReviewRequired: "Verification failed. A new verified revision is required before signing.",
    evidenceMismatch: "The model draft differs from the verified statements or citations. Treat the entire draft as unverified.",
    billingMismatch: "Codes, basis or hold disagree with the full source record. Release is blocked.",
    medicationConflict: "The caregiver and chart disagree on dose. Reconcile before billing.",
    assessmentMissing: "The current diagnosis is uncertain. Request the clinician’s assessment.",
    emBasisMissing: "Qualifying time or a supported decision-making level is missing.",
    patientStatusUnknown: "Confirm a qualifying prior professional service before coding.",
    urgentReview: "Current breathing difficulty or confusion. Stop routine work for urgent clinician assessment.",
    patientMismatch: "An unrelated source was quarantined. Verify patient identity before signing.",
    staleRevision: "Another action changed this visit. The latest revision has been loaded.",
    linkedCorrection: "A claim has already been sent. Route the amendment for linked correction.",
    dispute: "Review the denial with the payer. Clinical evidence is unchanged.",
    repairClaim: "Repair the rejected claim before resubmission."
};
const Row = (label, value) => `<div class="row"><span>${label}</span><b>${Escape(value)}</b></div>`;
const Notice = (msg) => `<p class="notice">${Escape(Reasons[msg] || msg)}</p>`;
const Button = (action, label, primary = true) => `<button class="${primary ? "primary" : "text"}" data-action="${action}">${label}</button>`;
const theme = El("theme");
const searchBox = El("search");
let people = [];
let selected = "V01", tab = "review", stage = 0, busy = false, focusId = "";
let detail;
let requestNumber = 0;
const reviewed = new Set();
function Theme() {
    document.documentElement.dataset.theme = theme.value;
    localStorage.setItem("clinicTheme", theme.value);
}
theme.value = localStorage.getItem("clinicTheme") || "System";
Theme();
theme.onchange = Theme;
function ErrorMessage(e) {
    const message = e instanceof Error ? e.message : String(e);
    El("error").textContent = Reasons[message] || message;
    El("error").hidden = false;
}
async function RequestData(path, body) {
    const response = await fetch("/api/visits" + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    const data = await response.json();
    if (!response.ok)
        throw new Error(data.detail || "Clinic unavailable");
    return data;
}
function Queue() {
    const list = people.filter(p => (tab !== "claims" || p.claim) && (p.name + " " + p.id).toLowerCase().includes(searchBox.value.trim().toLowerCase()));
    El("heading").textContent = tab === "claims" ? "Claims" : "Care gaps";
    El("people").innerHTML = list.map(p => `<button class="person ${p.id === selected ? "selected" : ""}" data-person="${p.id}">
    <b class="avatar">${Escape(p.name.split(" ").map(x => x[0]).join("").slice(0, 2))}</b><span><b>${Escape(p.name)}</b>
    <small>${p.age} years · ${p.id}</small></span><b class="tag">${tab === "claims" ? p.phase : "Day " + p.day}</b></button>`).join("") ||
        "<p class='sub'>" + (searchBox.value ? "No matching visits." : "No approved claims yet. Sign a note and approve billing first.") + "</p>";
}
function Tab(next) {
    tab = next;
    document.body.dataset.view = tab;
    document.querySelectorAll("[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
    Queue();
    if (tab !== "review") {
        searchBox.focus();
    }
}
function Latest(s) {
    if (s.claim && s.approval && s.claim.status !== "ready")
        return 3;
    if (s.signature)
        return 2;
    return s.note ? 1 : 0;
}
async function Open(id) {
    const n = ++requestNumber;
    const data = await RequestData("/" + id);
    if (n !== requestNumber)
        return;
    selected = id;
    detail = data;
    focusId = detail.state.note?.facts[0]?.refs[0][0] || "";
    stage = Latest(detail.state);
    Tab("review");
    Render();
    window.scrollTo(0, 0);
}
function Prepare(s) {
    return `<div class="title"><h2>Visit checklist</h2><span class="tag">Pre-visit</span></div>
    <p class="sub">Review these open questions with the family. Ticking a question records review only.</p>
    ${s.checklist.map(q => `<label class="question"><input type="checkbox" data-check="${q.topic}" ${reviewed.has(selected + q.topic) ? "checked" : ""}>
    <span>${Escape(q.question)}</span></label>`).join("")}
    <div class="actions">${s.note ? Button("toNote", "Review note") : Button("draft", "Draft SOAP note") + Button("hybrid", "Draft hybrid", false) + Button("llama", "Draft with Llama 3.2", false) + Button("openrouter", "OpenRouter hybrid", false)}</div>
    ${s.note ? "" : '<p class="sub">OpenRouter uses ' + Escape(detail.routerModel) + '. Only OpenRouter sends synthetic conversation and chart statements off this device. Both hybrids use local billing rules.</p>'}`;
}
function Note(s, n) {
    const lock = n.billing.hold;
    const issues = n.reviewReasons || [];
    const unverified = issues.includes("evidenceMismatch") ? '<strong>Unverified · </strong>' : "";
    const hosted = n.engine === "openrouter";
    const generated = hosted || n.model === "llama3.2:latest";
    const hybrid = hosted || n.engine === "hybrid";
    const blocked = issues.length > 0 || ["patientMismatch", "assessmentMissing", "urgentReview"].includes(lock);
    const factRows = Object.entries({ S: "Subjective", O: "Objective", A: "Assessment", P: "Plan" }).map(([k, label]) => {
        const texts = n.facts.filter(f => f.section === k).map(f => {
            const cites = f.refs.map(([id]) => {
                const src = detail.visit.sources.find(r => r.id === id);
                if (!src)
                    return '<span class="notice">Unknown source</span>';
                return `<button class="cite" data-ref="${id}">${src.speaker} · ${TimeLabel(src)}</button>`;
            }).join("");
            return `<p class="fact">${unverified}<span class="${f.refs.some(([id]) => id === focusId) ? "focusFact" : ""}">${generated ? Escape(f.speaker) + " · " : ""}${f.subject === "child" ? "" : Escape(f.subject) + " · "}${Escape(f.value)}</span>${cites}</p>`;
        }).join("");
        return `<h3 class="section">${label}</h3>${texts || '<p class="sub">No supported statement recorded.</p>'}`;
    }).join("");
    return `<div class="title"><h2>${n.alert ? "Urgent assessment" : "SOAP note"}</h2>
    <span class="tag">${s.signature ? "Signed" : s.phase === "rejected" ? "Rejected" : "Draft"} · v${s.revision}</span>
    ${!blocked ? '<button data-action="edit" class="text inline"><svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m4 16 12-12 4 4L8 20H4zM13 7l4 4"/></svg> Edit</button>' : ""}</div>
    ${generated ? '<p class="sub">' + (hosted ? "OpenRouter · " + Escape(n.model) + " · Rule-based coding" : hybrid ? "Hybrid · Llama 3.2 with rule-based coding" : "Local Llama 3.2") + " · " + (issues.length ? "Verification failed" : "Checks passed") + '</p>' : ""}
    ${issues.map(Notice).join("")}
    ${generated ? Row(hybrid ? "Rule-based suggestions" : "Model suggestions", (n.billing.diagnoses.join(", ") || "Review") + " · " + (n.billing.lines[0]?.code || "Review") + " · " + (n.billing.lines[0]?.basis || "review")) : ""}
    ${lock ? Notice(lock) : ""}${factRows}
    <div class="actions">${s.phase === "alert" ? Button("disposition", "Record urgent referral") :
        s.phase === "urgentReferral" ? "Urgent referral recorded. Routine billing suspended." :
            s.signature ? Button("toBilling", "Review billing") : s.phase === "rejected" ? Button("edit", "Revise note") :
                blocked ? generated ? Button("reject", "Reject draft", false) : "" : Button("sign", "Sign note") + Button("reject", "Reject draft", false)}
    ${!s.signature && !s.claim && !n.alert && s.phase === "draft" ? [
        generated ? Button("rulesRevision", "New rules-based revision", false) : "",
        n.engine !== "hybrid" ? Button("hybrid", "New hybrid revision", false) : "",
        !hosted ? Button("openrouter", "New OpenRouter revision", false) : "",
        !generated || hybrid ? Button("llama", "New Llama 3.2 revision", false) : ""
    ].join("") : ""}</div>
    ${!s.signature && !s.claim && !n.alert && s.phase === "draft" ? '<p class="sub">OpenRouter uses ' + Escape(detail.routerModel) + ' and sends synthetic source statements off this device. Other options stay local.</p>' : ""}
    ${!blocked && !s.signature ? '<p class="sub">Signing confirms this visit for Guardian. Billing requires separate approval.</p>' : ""}
    <div id="edit" hidden><h3>New revision</h3><p>Changes require a new signature and revoke any existing approval.</p>
    <label>Attested qualifying minutes <input type="number" id="minutes" min="1" max="120" value="${detail.visit.minutes ?? ""}"></label>
    ${!n.facts.some(f => f.value === "We reviewed the written action plan.") ? '<p><label><input type="checkbox" id="plan"> I reviewed the written action plan today.</label></p>' : ""}
    <div class="actions">${Button("amend", hosted ? "Save via OpenRouter" : "Save revision")}${Button("cancel", "Cancel", false)}</div></div>`;
}
function Billing(s, n) {
    const v = detail.visit, b = n.billing, line = b.lines[0], hold = b.hold || detail.routeHold;
    return `<div class="title"><h2>Billing review</h2><span class="tag">v${s.revision}</span></div>
    ${hold ? Notice(hold) : ""}${b.warning ? Notice(b.warning) : ""}
    ${Row("Diagnosis · ICD-10-CM", b.diagnoses.join(", ") || "Review")}
    ${Row("Office service · CPT", line?.code || "Review")}
    ${Row("Service basis", line?.basis === "time" ? v.minutes + " attested minutes" : line?.basis === "mdm" ? "Stable chronic illness · low risk" : "Review")}
    ${Row("Location", "Office · POS 11")}${Row("Coverage", "Molina Direct · Medi-Cal")}
    ${Row("Member", v.payer.member)}${Row("Benefits and route", detail.routeHold || "Verified · participating office")}
    ${line ? Row("1 unit · diagnosis pointer 1", "$120.00") : ""}
    ${s.claim?.review ? Notice(s.claim.review) : ""}
    <div class="actions">${!s.signature ? Button("toNote", "Return to note") : s.approval ?
        (s.phase === "approved" ? Button("send", "Submit to simulated payer") : Button("toOutcome", "View outcome")) :
        !hold && !s.claim ? Button("approve", "Approve billing") : ""}${Button("toNote", "Review note", false)}</div>
    <p class="sub">${s.approval ? "Approval recorded for this exact revision." : "Approval releases this checked packet to RCM."} No real claims are sent.</p>`;
}
function Outcome(s) {
    const c = s.claim;
    return `<div class="title"><h2>Claim outcome</h2><span class="tag">${c.status}</span></div>
    ${Row("Payer reference", c.ref || "Awaiting receipt")}${Row("Care task", s.gap.task)}${Row("Quality evidence", s.gap.quality + (s.gap.provisional ? " · provisional" : ""))}
    ${c.review ? Notice(c.review) : ""}
    ${c.posted ? Row("Charge", "$120.00") + Row("Deposit", "$" + (c.posted.paid / 100).toFixed(2)) + Row("Contract adjustment", "$" + (c.posted.adjustment / 100).toFixed(2)) + Row("Family balance", "$0.00") : ""}
    ${s.phase === "accepted" ? '<p class="notice">Intake accepted. Choose a simulated payer response.</p><div class="actions">' + Button("settle", "Post remittance") + Button("deny", "Deny", false) + Button("rejectClaim", "Reject", false) + "</div>" : ""}
    ${s.phase === "unknown" ? Button("send", "Query status") : ""}
    ${s.gap.provisional ? '<div class="actions">' + Button("confirm", "Check day 30 coverage", false) + "</div>" : ""}`;
}
function Evidence() {
    const { visit: v, state: s } = detail, g = s.gap;
    return `<h2>Source evidence</h2>
    <p class="sub">${stage === 0 ? "Emergency department · discharge home" : "Visit transcript and chart"}</p>
    ${stage === 0 ? `<div class="chunk"><h3>${Escape(v.chart.diagnosis)}</h3>
    <p>ED reason · SNOMED CT ${v.chart.reason}</p><p class="sub">ED treatment, allergies, prior attacks and discharge instructions are unavailable in this snapshot. Verify with the family.</p></div>` :
        `<div class="transcript">${v.sources.map(r => `<button id="quote-${r.id}" data-source="${r.id}" class="quote ${r.id === focusId ? "selected" : ""}">
      <small>${TimeLabel(r)}</small><b>${r.speaker}</b><span>${Escape(r.text)}</span></button>`).join("")}</div>`}
    <div class="chunk"><h2>Guardian</h2>${Row("Care task", g.task)}${Row("Quality", g.quality + (g.provisional ? " · provisional" : ""))}
    ${g.financial ? Row("Claim", g.financial) : ""}</div>
    <div class="chunk"><h2>Timeline</h2><div class="timeline">
    <div><b>ED visit · asthma</b><br><small>${DateLabel(g.index)}</small></div>
    <div><b>Clinical target</b><br><small>${DateLabel(g.target[0])} – ${DateLabel(g.target[1])}</small></div>
    <div><b>Quality deadline · AAF-E</b><br><small>${DateLabel(g.due)}</small></div></div></div>
    <details><summary>Activity history · ${detail.history.length}</summary>${detail.history.map(h => `<p class="sub">${h.version} · ${h.actor} · ${h.event}</p>`).join("")}</details>`;
}
function Render() {
    const { visit: v, state: s } = detail;
    El("visit").innerHTML = `<div class="eyebrow">Asthma follow-up</div><h1>${Escape(v.chart.name)}</h1>
    <p class="meta">${v.chart.age} years · Office visit · ${DateLabel(v.service)}</p>
    <div class="step">${Names.map((name, i) => `<button data-stage="${i}" ${i > Latest(s) ? "disabled" : ""} class="${i === stage ? "now" : ""}"><b>${i + 1}</b>${name}</button>`).join("<i></i>")}</div>
    ${stage === 0 ? Prepare(s) : stage === 1 ? Note(s, s.note) : stage === 2 ? Billing(s, s.note) : Outcome(s)}`;
    El("source").innerHTML = Evidence();
    El("visit").scrollTop = 0;
    El("source").scrollTop = 0;
}
async function Action(action) {
    if (action === "edit" || action === "cancel") {
        El("edit").hidden = action === "cancel";
        if (action === "edit")
            El("edit").scrollIntoView({ block: "nearest" });
        return;
    }
    if (action.startsWith("to")) {
        stage = action === "toNote" ? 1 : action === "toBilling" ? 2 : 3;
        Render();
        return;
    }
    const body = { action, version: detail.state.version };
    if (action === "llama" || action === "hybrid" || action === "openrouter" || action === "rulesRevision") {
        body.engine = action === "rulesRevision" ? "rules" : action;
        body.action = detail.state.note ? "amend" : "draft";
    }
    if (action === "amend") {
        if (detail.state.note?.engine)
            body.engine = detail.state.note.engine;
        else if (detail.state.note?.model === "llama3.2:latest")
            body.engine = "llama";
        const value = El("minutes").value;
        body.minutes = value ? Number(value) : null;
        body.planReviewed = !!document.getElementById("plan")?.checked;
    }
    if (body.engine === "llama" || body.engine === "hybrid" || body.engine === "openrouter") {
        El("visit").setAttribute("aria-busy", "true");
        El("visit").insertAdjacentHTML("afterbegin", '<p role="status" class="notice">' + (body.engine === "openrouter" ? "Generating via OpenRouter…" : "Generating locally with Llama 3.2…") + '</p>');
        El("visit").scrollTo(0, 0);
    }
    detail = await RequestData("/" + selected, body);
    focusId = detail.state.note?.facts[0]?.refs[0][0] || "";
    stage = Latest(detail.state);
    people = await RequestData("");
    Queue();
    Render();
    window.scrollTo(0, 0);
}
searchBox.oninput = Queue;
document.addEventListener("change", event => {
    const input = event.target;
    if (input.dataset.check) {
        const id = selected + input.dataset.check;
        if (input.checked)
            reviewed.add(id);
        else
            reviewed.delete(id);
    }
});
document.addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button || busy)
        return;
    const d = button.dataset;
    busy = true;
    El("error").hidden = true;
    try {
        if (d.tab) {
            Tab(d.tab);
            if (d.tab === "review")
                window.scrollTo(0, 0);
        }
        if (d.person)
            await Open(d.person);
        if (d.stage) {
            stage = Number(d.stage);
            Render();
        }
        if (d.action)
            await Action(d.action);
        if (d.ref || d.source) {
            focusId = (d.ref || d.source);
            document.querySelectorAll("[data-source]").forEach(b => b.classList.toggle("selected", b.dataset.source === focusId));
            document.querySelectorAll(".fact").forEach(p => p.querySelector("span")?.classList.toggle("focusFact", !!p.querySelector('[data-ref="' + focusId + '"]')));
            if (d.ref)
                El("quote-" + focusId).scrollIntoView({ block: "nearest" });
            if (d.source)
                document.querySelector(".focusFact")?.scrollIntoView({ block: "nearest" });
        }
    }
    catch (e) {
        ErrorMessage(e);
        await Open(selected).catch(ErrorMessage);
    }
    finally {
        El("visit").removeAttribute("aria-busy");
        busy = false;
    }
});
async function Start() {
    people = await RequestData("");
    await Open(selected);
}
Start().catch(ErrorMessage);
