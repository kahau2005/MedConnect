import test from "node:test";
import assert from "node:assert/strict";

import {
  applyDraftToSymptoms,
  buildDiagnosisPatchPayload,
  getAppliedDraftBlockCode,
  parseSaveConflict,
} from "./diagnosisLogic.js";

function makeDraft(overrides = {}) {
  return {
    id: 501,
    version_number: 1,
    status: "READY",
    freshness: "CURRENT",
    sources: [
      { ref: "m1", text: "Em đau đầu 4 ngày", role: "PATIENT", created_at: "2026-12-28T01:00:00Z", status: "CURRENT" },
      { ref: "r1", text: "Đau nửa đầu", role: "PATIENT", created_at: "2026-12-27T08:00:00Z", status: "CURRENT" },
    ],
    structured_payload: {
      findings: [
        { id: "f1", symptom: "Đau đầu", status: "reported", duration: "4 ngày", sources: ["m1"] },
        { id: "f2", symptom: "Sốt", status: "denied", sources: ["m1"] },
      ],
      unconfirmed_booking_details: [
        { id: "ub1", category: "findings", text: "Đau nửa đầu", status: "reported", sources: ["r1"] },
      ],
      unanswered_questions: [
        { id: "uq1", text: "Chưa trả lời về buồn nôn", sources: ["m1"] },
      ],
    },
    ...overrides,
  };
}

test("applyDraftToSymptoms supports direct replace, append, replace, one-step undo snapshot, and same-draft union", () => {
  const draft = makeDraft();

  const direct = applyDraftToSymptoms({
    symptoms: "",
    appliedDraft: null,
    draft,
    selectedIds: { f1: true, uq1: true },
    mode: "replace",
  });
  assert.equal(direct.ok, true);
  assert.equal(direct.symptoms, "Triệu chứng:\n- Đau đầu (Thời gian: 4 ngày)");
  assert.deepEqual(direct.appliedDraft, { draftId: 501, versionNumber: 1, selectedItemIds: ["f1"] });
  assert.deepEqual(direct.undoSnapshot, { previousSymptoms: "", previousAppliedDraft: null });

  const appended = applyDraftToSymptoms({
    symptoms: "Bác sĩ ghi tay",
    appliedDraft: null,
    draft,
    selectedIds: { f1: true },
    mode: "append",
  });
  assert.equal(appended.ok, true);
  assert.equal(appended.symptoms, "Bác sĩ ghi tay\n\nTriệu chứng:\n- Đau đầu (Thời gian: 4 ngày)");
  assert.equal(appended.undoSnapshot.previousSymptoms, "Bác sĩ ghi tay");

  const sameDraftAppend = applyDraftToSymptoms({
    symptoms: direct.symptoms,
    appliedDraft: direct.appliedDraft,
    draft,
    selectedIds: { f2: true },
    mode: "append",
  });
  assert.equal(sameDraftAppend.ok, true);
  assert.deepEqual(sameDraftAppend.appliedDraft.selectedItemIds, ["f1", "f2"]);
  assert.deepEqual(sameDraftAppend.undoSnapshot.previousAppliedDraft, direct.appliedDraft);
});

test("applyDraftToSymptoms prevents mixing drafts and blocks unusable or reminder-only drafts", () => {
  const v1Applied = { draftId: 501, versionNumber: 1, selectedItemIds: ["f1"] };
  const v2 = makeDraft({ id: 502, version_number: 2 });

  const mixed = applyDraftToSymptoms({
    symptoms: "Triệu chứng:\n- Đau đầu",
    appliedDraft: v1Applied,
    draft: v2,
    selectedIds: { f1: true },
    mode: "append",
  });
  assert.deepEqual(mixed, { ok: false, reason: "cannot_mix_drafts" });

  const replaced = applyDraftToSymptoms({
    symptoms: "Triệu chứng:\n- Đau đầu",
    appliedDraft: v1Applied,
    draft: v2,
    selectedIds: { f2: true },
    mode: "replace",
  });
  assert.equal(replaced.ok, true);
  assert.equal(replaced.appliedDraft.draftId, 502);
  assert.deepEqual(replaced.appliedDraft.selectedItemIds, ["f2"]);
  assert.deepEqual(replaced.undoSnapshot.previousAppliedDraft, v1Applied);

  assert.deepEqual(
    applyDraftToSymptoms({ draft: makeDraft({ status: "APPROVED" }), selectedIds: { f1: true } }),
    { ok: false, reason: "draft_not_usable" },
  );
  assert.deepEqual(
    applyDraftToSymptoms({ draft: makeDraft({ freshness: "CHANGED" }), selectedIds: { f1: true } }),
    { ok: false, reason: "draft_not_usable" },
  );
  assert.deepEqual(
    applyDraftToSymptoms({ draft: makeDraft(), selectedIds: { f1: true }, freshnessCheckFailed: true }),
    { ok: false, reason: "draft_not_usable" },
  );
  assert.deepEqual(
    applyDraftToSymptoms({ draft: makeDraft(), selectedIds: { uq1: true } }),
    { ok: false, reason: "no_selection" },
  );
});

test("buildDiagnosisPatchPayload preserves exact updated_at and enforces draft_id/selected_item_ids/accept_new_messages contract", () => {
  const exactUpdatedAt = "2026-12-28T10:15:30.123456+07:00";

  const manual = buildDiagnosisPatchPayload({
    symptoms: "Đau đầu nhẹ",
    diseaseId: 7,
    updatedAt: exactUpdatedAt,
    appliedDraft: null,
    acceptNewMessages: true,
  });
  assert.deepEqual(manual, {
    symptoms: "Đau đầu nhẹ",
    diagnosis: 7,
    updated_at: exactUpdatedAt,
  });
  assert.equal("draft_id" in manual, false);
  assert.equal("selected_item_ids" in manual, false);
  assert.equal("accept_new_messages" in manual, false);

  const withDraft = buildDiagnosisPatchPayload({
    symptoms: "Triệu chứng:\n- Đau đầu",
    diseaseId: 7,
    updatedAt: exactUpdatedAt,
    appliedDraft: { draftId: 501, versionNumber: 1, selectedItemIds: ["f1", "f2"] },
  });
  assert.deepEqual(withDraft, {
    symptoms: "Triệu chứng:\n- Đau đầu",
    diagnosis: 7,
    updated_at: exactUpdatedAt,
    draft_id: 501,
    selected_item_ids: ["f1", "f2"],
  });
  assert.equal("accept_new_messages" in withDraft, false);

  const accepted = buildDiagnosisPatchPayload({
    symptoms: "Triệu chứng:\n- Đau đầu",
    diseaseId: 7,
    updatedAt: exactUpdatedAt,
    appliedDraft: { draftId: 501, versionNumber: 1, selectedItemIds: ["f1"] },
    acceptNewMessages: true,
  });
  assert.equal(accepted.accept_new_messages, true);
});

test("parseSaveConflict and getAppliedDraftBlockCode handle all 409 codes and matching-draft blocks", () => {
  for (const code of [
    "version_conflict",
    "source_changed",
    "source_unverified",
    "draft_unavailable",
    "new_messages",
  ]) {
    const parsed = parseSaveConflict({
      response: { status: 409, data: { code, detail: `Detail for ${code}` } },
    });
    assert.deepEqual(parsed, { code, detail: `Detail for ${code}` });
  }

  assert.equal(parseSaveConflict({ response: { status: 409, data: { code: "other" } } }), null);
  assert.equal(parseSaveConflict({ response: { status: 400, data: { code: "version_conflict" } } }), null);

  const applied = { draftId: 501, versionNumber: 1, selectedItemIds: ["f1"] };
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ freshness: "CURRENT" }), freshnessCheckFailed: false }), null);
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ freshness: "NEW_MESSAGES" }), freshnessCheckFailed: false }), null);
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ freshness: "CHANGED" }), freshnessCheckFailed: false }), "source_changed");
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ freshness: "UNVERIFIED" }), freshnessCheckFailed: false }), "source_unverified");
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ freshness: "CURRENT" }), freshnessCheckFailed: true }), "source_unverified");
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ status: "DISMISSED" }), freshnessCheckFailed: false }), "draft_unavailable");
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ status: "APPROVED" }), freshnessCheckFailed: false }), "draft_unavailable");
  assert.equal(getAppliedDraftBlockCode(applied, { draft: makeDraft({ id: 502, freshness: "CHANGED" }), freshnessCheckFailed: false }), null);
});
