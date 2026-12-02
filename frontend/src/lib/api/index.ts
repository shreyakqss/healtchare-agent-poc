import { API_ROOT, http, readCookie, readSse, WORKSPACE_CASES } from "@/lib/api/client";
import type {
  AdminDoctor, AdminDoctors, ChangeHoursRequest, DoctorDetails, UpdateDoctorRequest, DoctorPreview, HoursChangePreview, DoctorRemoval, DoctorRemovalCheck, NewDoctorRequest, AppointmentRequestResult, AssistantReply, Attachment, AttachmentSkipResponse, AuditEvent, CaseDetail,
  CaseListItem, ConsultationNote, ConsultationNoteRequest, FinalizeRequest, ReferralRequest, HMSPractitioner, HMSStatus, HospitalConfig,
  HospitalSummary, IdentityFormRequest, IntakeConfig, LinkedPatientRecord, MessageResponse, PastPatientItem, PatientCase, PatientVisitItem, PreviousVisit, VisitType,
  ProposedDiagnosis, ReportEditProposal, ReportSection, Review, ReviewRequest, Roster, SessionResponse, Slot, StopQuestionsResponse, Summary, TurnEvent,
} from "@/lib/api/types";

export { ApiError } from "@/lib/api/client";
export type * from "@/lib/api/types";

export const intakeApi = {
  greeting: () => http.get<{ text: string }>("/intake-sessions/greeting"),
  linkedRecord: () => http.get<LinkedPatientRecord | null>("/intake-sessions/linked-record"),
  start: (body: { visit_type?: VisitType; follow_up_of?: string | null } = {}) =>
    http.post<SessionResponse>("/intake-sessions", body),
  followUpOptions: () => http.get<PreviousVisit[]>("/intake-sessions/follow-up-options"),
  saveProfile: (payload: IdentityFormRequest) => http.put<LinkedPatientRecord>("/intake-sessions/profile", payload),
  get: (sessionId: string) => http.get<SessionResponse>(`/intake-sessions/${sessionId}`),
  consent: (sessionId: string, granted: boolean) => http.post<SessionResponse>(`/intake-sessions/${sessionId}/consent`, { granted }),
  submitIdentity: (sessionId: string, payload: IdentityFormRequest) =>
    http.post<SessionResponse>(`/intake-sessions/${sessionId}/identity`, payload),
  send: (sessionId: string, content: string) => http.post<MessageResponse>(`/intake-sessions/${sessionId}/messages`, { content }),
  /** Stop the focused history; `confirm` = go on after the AI's warning. */
  stopQuestions: (sessionId: string, confirm: boolean) =>
    http.post<StopQuestionsResponse>(`/intake-sessions/${sessionId}/stop-questions`, { confirm }),
  async *stream(sessionId: string, content: string, signal?: AbortSignal): AsyncGenerator<TurnEvent> {
    const csrf = readCookie("careflow_csrf");
    const res = await fetch(`${API_ROOT}/intake-sessions/${sessionId}/messages/stream`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(csrf ? { "x-csrf-token": csrf } : {}) },
      body: JSON.stringify({ content }),
      signal,
    });
    yield* readSse<TurnEvent>(res);
  },
};

export const casesApi = {
  list: () => http.get<CaseListItem[]>(`/cases?limit=${WORKSPACE_CASES}`),
  pastPatients: () => http.get<PastPatientItem[]>("/cases/past-patients"),
  get: (caseId: string) => http.get<CaseDetail>(`/cases/${caseId}`),
  patientList: () => http.get<PatientVisitItem[]>("/cases/my-visits"),
  patientGet: (caseId: string) => http.get<PatientCase>(`/cases/${caseId}/patient-view`),
  selectSlot: (caseId: string, slotId: string) => http.post<PatientCase>(`/cases/${caseId}/appointment-slot`, { slot_id: slotId }),
  audit: (caseId: string) => http.get<AuditEvent[]>(`/cases/${caseId}/audit`),
  upload: (caseId: string, file: File, kind: string, uploadedBy = "patient") => {
    const form = new FormData();
    form.append("file", file);
    form.append("kind", kind);
    form.append("uploaded_by", uploadedBy);
    return http.form<Attachment>(`/cases/${caseId}/attachments`, form);
  },
  /** Several files, each with its own kind. Pre-screening is considered once, after all of them. */
  uploadMany: (caseId: string, items: { file: File; kind: string }[], uploadedBy = "patient") => {
    const form = new FormData();
    for (const { file, kind } of items) {
      form.append("files", file);
      form.append("kinds", kind);
    }
    form.append("uploaded_by", uploadedBy);
    return http.form<Attachment[]>(`/cases/${caseId}/attachments/batch`, form);
  },
  fileUrl: (caseId: string, attachmentId: string) => `${API_ROOT}/cases/${caseId}/attachments/${attachmentId}/file`,
  letterheadUrl: (caseId: string) => `${API_ROOT}/cases/${caseId}/letterhead`,
  /** Released visits only. Clinician: the full OPD record or the patient copy. */
  reportPdfUrl: (caseId: string, copy: "full" | "patient") => `${API_ROOT}/cases/${caseId}/report.pdf?copy=${copy}`,
  /** Released visits only. The patient's own prescription & advice sheet. */
  patientReportPdfUrl: (caseId: string) => `${API_ROOT}/cases/${caseId}/patient-report.pdf`,
  skipAttachment: (caseId: string, kind: string, reason?: string) =>
    http.post<AttachmentSkipResponse>(`/cases/${caseId}/attachments/skip`, { kind, reason }),
  prescreen: (caseId: string) => http.post<CaseDetail>(`/cases/${caseId}/prescreen`),
  review: (caseId: string, body: ReviewRequest) => http.post<Review>(`/cases/${caseId}/review`, body),
  addNote: (caseId: string, body: ConsultationNoteRequest) => http.post<ConsultationNote>(`/cases/${caseId}/consultation-notes`, body),
  finalize: (caseId: string, body: FinalizeRequest) => http.post<CaseDetail>(`/cases/${caseId}/finalize`, body),
  refer: (caseId: string, body: ReferralRequest) => http.post<CaseDetail>(`/cases/${caseId}/referrals`, body),
  assistantChat: (caseId: string, message: string, doctorContext: string) =>
    http.post<AssistantReply>(`/cases/${caseId}/assistant`, { message, doctor_context: doctorContext }),
  regenerateDiagnosis: (caseId: string) => http.post<Summary>(`/cases/${caseId}/ai-diagnosis`),
  draftReport: (caseId: string) => http.post<Record<ReportSection, string>>(`/cases/${caseId}/report/draft`),
  reportAssistant: (caseId: string, instruction: string, sections: Record<ReportSection, string>) =>
    http.post<ReportEditProposal>(`/cases/${caseId}/report/assistant`, { instruction, sections }),
  proposedDiagnoses: (caseId: string, reply: string) =>
    http.post<ProposedDiagnosis[]>(`/cases/${caseId}/ai-diagnosis/proposed`, { reply }),
  addDiagnosis: (caseId: string, d: ProposedDiagnosis) =>
    http.post<Summary>(`/cases/${caseId}/ai-diagnosis/differentials`, d),
  decideDiagnosis: (caseId: string, index: number, condition: string, decision: "accept" | "edit" | "dismiss", text?: string) =>
    http.post<Summary>(`/cases/${caseId}/ai-diagnosis/decisions`, { index, condition, decision, text }),
};

export const hospitalApi = {
  intakeConfig: () => http.get<IntakeConfig>("/hospital/intake-config"),
  config: () => http.get<HospitalConfig & { hospital_id: string }>("/hospital/config"),
  roster: () => http.get<Roster>("/hospital/roster"),
  list: () => http.get<HospitalSummary[]>("/hospital/hospitals"),
  getJson: (id: string) => http.get<HospitalConfig>(`/hospital/hospitals/${id}/json`),
  saveJson: (id: string, cfg: HospitalConfig) => http.put<HospitalConfig>(`/hospital/hospitals/${id}/json`, cfg),
  getYaml: (id: string) => http.get<{ hospital_id: string; yaml: string }>(`/hospital/hospitals/${id}/yaml`),
  saveYaml: (id: string, yaml: string) => http.put<HospitalConfig>(`/hospital/hospitals/${id}/yaml`, { yaml }),
  create: (hospital_id: string, yaml?: string) => http.post<HospitalSummary>("/hospital/hospitals", { hospital_id, yaml }),
  activate: (id: string) => http.post<HospitalSummary>(`/hospital/hospitals/${id}/activate`),
  remove: (id: string) => http.del<void>(`/hospital/hospitals/${id}`),
  uploadLetterhead: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return http.form<HospitalSummary>(`/hospital/hospitals/${id}/letterhead`, form);
  },
  letterheadUrl: (id: string) => `${API_ROOT}/hospital/hospitals/${id}/letterhead/file`,
};

export const hmsApi = {
  status: () => http.get<HMSStatus>("/hms/status"),
  practitioners: () => http.get<HMSPractitioner[]>("/hms/practitioners"),
  slots: (departmentId: string, practitionerId?: string, limit = 5) =>
    http.get<Slot[]>(`/hms/slots?department_id=${departmentId}${practitionerId ? `&practitioner_id=${practitionerId}` : ""}&limit=${limit}`),
  requests: () => http.get<AppointmentRequestResult[]>("/hms/appointment-requests"),
};

export const adminDoctorsApi = {
  list: () => http.get<AdminDoctors>("/admin/doctors"),
  preview: (body: NewDoctorRequest) => http.post<DoctorPreview>("/admin/doctors/preview", body),
  create: (body: NewDoctorRequest) => http.post<AdminDoctor>("/admin/doctors", body),
  details: (id: number) => http.get<DoctorDetails>(`/admin/doctors/${id}`),
  update: (id: number, body: UpdateDoctorRequest) => http.put<AdminDoctor>(`/admin/doctors/${id}`, body),
  extendHours: (id: number, weeks: number) => http.post<AdminDoctor>(`/admin/doctors/${id}/extend-hours`, { weeks }),
  previewHours: (id: number, body: ChangeHoursRequest) => http.post<HoursChangePreview>(`/admin/doctors/${id}/hours/preview`, body),
  changeHours: (id: number, body: ChangeHoursRequest) => http.put<AdminDoctor>(`/admin/doctors/${id}/hours`, body),
  removalCheck: (id: number) => http.get<DoctorRemovalCheck>(`/admin/doctors/${id}/removal`),
  remove: (id: number) => http.del<DoctorRemoval>(`/admin/doctors/${id}`),
  reactivate: (id: number) => http.post<AdminDoctor>(`/admin/doctors/${id}/reactivate`),
};
