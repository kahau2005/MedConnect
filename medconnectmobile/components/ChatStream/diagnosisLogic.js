import {
  buildAppliedSymptomsText,
  canUseDraft,
  getSelectedApplicableItemIds,
  hasChangedSources,
} from "./scribeLogic.js";

const SAVE_CONFLICT_CODES = new Set([
  "version_conflict",
  "source_changed",
  "source_unverified",
  "draft_unavailable",
  "new_messages",
]);

export function parseSaveConflict(error) {
  if (error?.response?.status !== 409) return null;
  const data = error.response.data;
  const code = typeof data?.code === "string" ? data.code.trim().toLowerCase() : "";
  if (!SAVE_CONFLICT_CODES.has(code)) return null;
  const detail =
    typeof data?.detail === "string" && data.detail.trim() !== ""
      ? data.detail.trim()
      : "Không thể lưu do xung đột dữ liệu. Vui lòng kiểm tra lại.";
  return { code, detail };
}

export function getAppliedDraftBlockCode(appliedDraft, scribeState) {
  if (!appliedDraft) return null;
  const draft = scribeState?.draft;
  if (draft?.id == null || String(draft.id) !== String(appliedDraft.draftId)) {
    return null;
  }
  if (draft.status !== "READY") return "draft_unavailable";
  if (hasChangedSources(draft) || draft.freshness === "CHANGED") return "source_changed";
  if (scribeState.freshnessCheckFailed || draft.freshness === "UNVERIFIED") {
    return "source_unverified";
  }
  return null;
}

export function applyDraftToSymptoms({
  symptoms = "",
  appliedDraft = null,
  draft,
  selectedIds = {},
  mode = "replace",
  appointmentCreatedAt = null,
  freshnessCheckFailed = false,
}) {
  if (!canUseDraft(draft, { freshnessCheckFailed })) {
    return { ok: false, reason: "draft_not_usable" };
  }
  const selectedItemIds = getSelectedApplicableItemIds(draft.structured_payload, selectedIds);
  if (selectedItemIds.length === 0) {
    return { ok: false, reason: "no_selection" };
  }

  const sameDraft =
    appliedDraft != null && String(appliedDraft.draftId) === String(draft.id);
  if (mode === "append" && appliedDraft != null && !sameDraft) {
    return { ok: false, reason: "cannot_mix_drafts" };
  }

  const formatted = buildAppliedSymptomsText(draft, selectedIds, { appointmentCreatedAt });
  if (!formatted) return { ok: false, reason: "no_selection" };

  const nextSymptoms =
    mode === "append" && symptoms.trim() !== ""
      ? `${symptoms.trimEnd()}\n\n${formatted}`
      : formatted;
  const nextSelectedIds =
    mode === "append" && sameDraft
      ? [...new Set([...appliedDraft.selectedItemIds, ...selectedItemIds])]
      : selectedItemIds;

  return {
    ok: true,
    symptoms: nextSymptoms,
    appliedDraft: {
      draftId: draft.id,
      versionNumber: draft.version_number ?? null,
      selectedItemIds: nextSelectedIds,
    },
    undoSnapshot: {
      previousSymptoms: symptoms,
      previousAppliedDraft: appliedDraft,
    },
  };
}

export function buildDiagnosisPatchPayload({
  symptoms,
  diseaseId,
  updatedAt,
  appliedDraft = null,
  acceptNewMessages = false,
}) {
  const payload = { updated_at: updatedAt };
  if (symptoms !== undefined) payload.symptoms = symptoms;
  if (diseaseId != null) payload.diagnosis = diseaseId;
  if (appliedDraft != null) {
    payload.draft_id = appliedDraft.draftId;
    payload.selected_item_ids = [...appliedDraft.selectedItemIds];
    if (acceptNewMessages === true) payload.accept_new_messages = true;
  }
  return payload;
}
