import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate as settle } from "node:timers/promises";

import {
  buildAppliedSymptomsText,
  buildDefaultSelections,
  canUseDraft,
  canUseScribe,
  createScribeController,
  formatScribeItem,
  formatSourceTimestamp,
  getFreshnessNotice,
  getSelectedApplicableItemIds,
  getSelectionCounts,
  getVisibleGroups,
  resolveItemSources,
} from "./scribeLogic.js";

const ENDPOINTS = {
  scribe_note_drafts: (id) => `/appointments/${id}/note-drafts/`,
  scribe_note_draft_request: (id, reqId) => `/appointments/${id}/note-draft-requests/${reqId}/`,
  scribe_dismiss_draft: (id, draftId) => `/appointments/${id}/note-drafts/${draftId}/dismiss/`,
};

const DOCTOR = { id: 10, role: "DOCTOR" };
const OTHER_DOCTOR = { id: 11, role: "DOCTOR" };
const PATIENT = { id: 20, role: "PATIENT" };
const PENDING_APPT = { id: 101, doctor: 10, status: "PENDING" };

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const POLL_INTERVAL_MS = 2000;
const MAX_POLL_ATTEMPTS = 30;

async function advancePolls(t, count = 1) {
  for (let i = 0; i < count; i++) {
    t.mock.timers.tick(POLL_INTERVAL_MS);
    await settle();
  }
}

function makeFullDraft(overrides = {}) {
  return {
    id: 501,
    version_number: 1,
    status: "READY",
    freshness: "CURRENT",
    new_messages: [],
    sources: [
      { ref: "m1", text: "Em đau đầu 4 ngày rồi", role: "PATIENT", created_at: "2026-12-28T01:00:00Z", status: "CURRENT" },
      { ref: "m2", text: "Có buồn nôn hay sốt không?", role: "DOCTOR", created_at: "2026-12-28T01:01:00Z", status: "CURRENT" },
      { ref: "m3", text: "Không sốt, đôi lúc hơi chóng mặt", role: "PATIENT", created_at: "2026-12-28T01:02:00Z", status: "CURRENT" },
      { ref: "r1", text: "Đau nửa đầu từ tuần trước", role: "PATIENT", created_at: "2026-12-27T08:00:00Z", status: "CURRENT" },
    ],
    structured_payload: {
      findings: [
        { id: "f1", symptom: "Đau đầu", status: "reported", duration: "4 ngày", progression: "Tăng nhẹ buổi tối", sources: ["m1"] },
        { id: "f2", symptom: "Sốt", status: "denied", sources: ["m3"] },
      ],
      medication_history: [
        { id: "med1", medication: "Paracetamol", status: "used", dose: "500mg", response: "Đỡ nhẹ", sources: ["m1"] },
      ],
      relevant_history: [
        { id: "rh1", condition: "Rối loạn tiền đình", status: "reported", relationship: "Mẹ", timeframe: "5 năm", sources: ["m1"] },
      ],
      allergies: [
        { id: "al1", substance: "Penicillin", status: "reported", reaction: "Nổi mẩn", sources: ["m1"] },
      ],
      reported_vitals: [
        { id: "vt1", name: "Nhiệt độ", value: "36.8", unit: "°C", measured_at: "Sáng nay", sources: ["m3"] },
      ],
      unconfirmed_booking_details: [
        { id: "ub1", category: "findings", text: "Đau nửa đầu từ tuần trước", status: "reported", sources: ["r1"] },
      ],
      conflicts: [
        { id: "cf1", category: "findings", text: "Thời gian đau đầu 4 ngày và từ tuần trước", sources: ["r1", "m1"] },
      ],
      unanswered_questions: [
        { id: "uq1", text: "Bệnh nhân chưa trả lời về buồn nôn", sources: ["m2", "m3"] },
      ],
    },
    ...overrides,
  };
}

function setupHarness({ postImpl, getImpl } = {}) {
  const calls = { post: [], get: [] };
  let state;
  const controller = createScribeController({
    endpoints: ENDPOINTS,
    onStateChange: (next) => {
      state = next;
    },
    createAuthApi: (token) => ({
      async post(url, body, config) {
        calls.post.push({ token, url, body, config });
        return postImpl
          ? postImpl(url, body, config, calls.post.length)
          : { status: 202, data: { request_id: 77, status: "QUEUED", error_code: null } };
      },
      async get(url, config) {
        calls.get.push({ token, url, config });
        return getImpl
          ? getImpl(url, config, calls.get.length)
          : { status: 200, data: { request_id: 77, status: "SUCCEEDED", error_code: null, draft: makeFullDraft() } };
      },
    }),
  });

  controller.configure({ user: DOCTOR, appointment: PENDING_APPT, token: "tok-doc-10" });
  controller.setVisibility({ modalOpen: true, appActive: true });

  return { controller, calls, getState: () => state };
}

test("canUseScribe enforces assigned DOCTOR and PENDING appointment only", () => {
  assert.equal(canUseScribe({ user: DOCTOR, appointment: PENDING_APPT }), true);
  assert.equal(canUseScribe({ user: PATIENT, appointment: PENDING_APPT }), false);
  assert.equal(canUseScribe({ user: { id: 1, role: "ADMIN" }, appointment: PENDING_APPT }), false);
  assert.equal(canUseScribe({ user: OTHER_DOCTOR, appointment: PENDING_APPT }), false);
  assert.equal(canUseScribe({ user: DOCTOR, appointment: { ...PENDING_APPT, status: "SCHEDULED" } }), false);
  assert.equal(canUseScribe({ user: DOCTOR, appointment: { ...PENDING_APPT, status: "COMPLETED" } }), false);
  assert.equal(canUseScribe({ user: DOCTOR, appointment: { ...PENDING_APPT, doctor: null } }), false);
});

test("on-demand only: opening modal never triggers POST automatically", () => {
  const { calls, getState } = setupHarness();
  assert.equal(calls.post.length, 0);
  assert.equal(calls.get.length, 0);
  assert.equal(getState().phase, "idle");
});

test("double tap during in-flight POST sends only one request with Idempotency-Key", async () => {
  const postDeferred = createDeferred();
  const { controller, calls, getState } = setupHarness({
    postImpl: () => postDeferred.promise,
    getImpl: () => ({ data: { request_id: 88, status: "SUCCEEDED", draft: makeFullDraft() } }),
  });

  const first = controller.generate({ forceRegenerate: false });
  const second = controller.generate({ forceRegenerate: false });

  assert.equal(calls.post.length, 1);
  assert.equal(calls.post[0].url, "/appointments/101/note-drafts/");
  assert.deepEqual(calls.post[0].body, { force_regenerate: false });
  assert.ok(calls.post[0].config.headers["Idempotency-Key"]);
  assert.equal(await second, false);

  postDeferred.resolve({ status: 202, data: { request_id: 88, status: "QUEUED", error_code: null } });
  assert.equal(await first, true);
  assert.equal(getState().phase, "ready");
});

test("retrying same POST after transient failure reuses Idempotency-Key; force regenerate uses new key", async () => {
  let attempt = 0;
  const { controller, calls, getState } = setupHarness({
    postImpl: () => {
      attempt += 1;
      if (attempt === 1) {
        const err = new Error("Network Error");
        err.isAxiosError = true;
        throw err;
      }
      return attempt === 2
        ? { status: 200, data: { request_id: 91, status: "SUCCEEDED" } }
        : { status: 202, data: { request_id: 92, status: "QUEUED" } };
    },
    getImpl: (url) => ({
      data: {
        request_id: url.includes("/92/") ? 92 : 91,
        status: "SUCCEEDED",
        draft: makeFullDraft({ id: url.includes("/92/") ? 502 : 501, version_number: url.includes("/92/") ? 2 : 1 }),
      },
    }),
  });

  assert.equal(await controller.generate({ forceRegenerate: false }), false);
  assert.equal(getState().phase, "error");
  const firstKey = calls.post[0].config.headers["Idempotency-Key"];
  assert.ok(firstKey);

  assert.equal(await controller.generate({ forceRegenerate: false }), true);
  assert.equal(calls.post[1].config.headers["Idempotency-Key"], firstKey);

  assert.equal(await controller.generate({ forceRegenerate: true }), true);
  assert.deepEqual(calls.post[2].body, { force_regenerate: true });
  assert.notEqual(calls.post[2].config.headers["Idempotency-Key"], firstKey);

  await controller.generate({ forceRegenerate: true });
  assert.notEqual(calls.post[3].config.headers["Idempotency-Key"], calls.post[2].config.headers["Idempotency-Key"]);
});

test("polling stops after 30 attempts and resumes the same request without regenerating", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { controller, calls, getState } = setupHarness({
    getImpl: (_url, _config, attempt) => attempt <= MAX_POLL_ATTEMPTS
      ? { data: { request_id: 77, status: "PROCESSING" } }
      : { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } },
  });

  await controller.generate();
  assert.equal(getState().phase, "polling");
  t.mock.timers.tick(POLL_INTERVAL_MS - 1);
  assert.equal(calls.get.length, 1);
  t.mock.timers.tick(1);
  await settle();
  assert.equal(calls.get.length, 2);
  await advancePolls(t, MAX_POLL_ATTEMPTS - 2);
  assert.equal(getState().phase, "timeout");
  await advancePolls(t);
  assert.equal(calls.get.length, MAX_POLL_ATTEMPTS);

  await controller.resumePolling();
  assert.equal(getState().phase, "ready");
  assert.equal(calls.post.length, 1);
  assert.equal(calls.get.length, MAX_POLL_ATTEMPTS + 1);
  assert.equal(calls.get.at(-1).url, calls.get[0].url);
});

test("backgrounding and closing stop polling; returning resumes active request", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { controller, calls, getState } = setupHarness({
    getImpl: (_url, _config, attempt) => attempt === 1
      ? { data: { request_id: 77, status: "QUEUED" } }
      : { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } },
  });

  await controller.generate({ forceRegenerate: false });
  assert.equal(getState().phase, "polling");
  controller.setVisibility({ appActive: false });
  await advancePolls(t);
  assert.equal(calls.get.length, 1);

  controller.setVisibility({ appActive: true });
  await settle();
  assert.equal(getState().phase, "ready");
  assert.equal(calls.get.length, 2);

  // Closing modal aborts in-flight poll and ignores stale result.
  const pendingGet = createDeferred();
  const h2 = setupHarness({ getImpl: () => pendingGet.promise });
  const genPromise = h2.controller.generate({ forceRegenerate: false });
  await settle();
  assert.equal(h2.calls.get.length, 1);

  h2.controller.setVisibility({ modalOpen: false });
  assert.equal(h2.calls.get[0].config.signal.aborted, true);
  pendingGet.resolve({ data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } });
  await genPromise;
  assert.equal(h2.getState().draft, null);
});

test("switching account or appointment cancels stale effects and clears draft", async () => {
  const postDeferred = createDeferred();
  const { controller, getState } = setupHarness({ postImpl: () => postDeferred.promise });

  const pending = controller.generate({ forceRegenerate: false });
  controller.configure({
    user: OTHER_DOCTOR,
    appointment: { id: 202, doctor: 11, status: "PENDING" },
    token: "tok-doc-11",
  });

  postDeferred.resolve({ status: 202, data: { request_id: 77, status: "QUEUED" } });
  assert.equal(await pending, false);
  assert.equal(getState().requestId, null);
  assert.equal(getState().draft, null);
  assert.equal(getState().scopeKey, "11:202");
});

test("all 8 groups follow spec order, exact schema fields, negation, and default selections", () => {
  const draft = makeFullDraft();
  assert.deepEqual(
    getVisibleGroups(draft.structured_payload).map((g) => g.key),
    [
      "conflicts",
      "unconfirmed_booking_details",
      "findings",
      "medication_history",
      "relevant_history",
      "allergies",
      "reported_vitals",
      "unanswered_questions",
    ],
  );
  assert.deepEqual(getVisibleGroups({ findings: [{ id: "f1", symptom: "Ho", status: "reported", sources: ["m1"] }], allergies: [] }).map((g) => g.key), ["findings"]);

  const defaults = buildDefaultSelections(draft.structured_payload);
  assert.deepEqual(Object.keys(defaults).sort(), ["al1", "f1", "f2", "med1", "rh1", "vt1"]);
  assert.deepEqual(getSelectionCounts(draft.structured_payload, defaults), { selected: 6, total: 8 });

  const finding = formatScribeItem(draft.structured_payload.findings[0], "findings");
  assert.equal(finding.title, "Đau đầu");
  assert.equal(finding.isDenied, false);
  assert.equal(finding.badges[0].label, "Ghi nhận");
  assert.deepEqual(finding.details.map((d) => [d.label, d.value]), [
    ["Thời gian", "4 ngày"],
    ["Diễn biến", "Tăng nhẹ buổi tối"],
  ]);

  const denied = formatScribeItem(draft.structured_payload.findings[1], "findings");
  assert.equal(denied.isDenied, true);
  assert.equal(denied.badges[0].label, "Phủ nhận");
  assert.equal(denied.badges[0].tone, "danger");

  const med = formatScribeItem(draft.structured_payload.medication_history[0], "medication_history");
  assert.equal(med.badges[0].label, "Đã dùng");

  const vital = formatScribeItem(draft.structured_payload.reported_vitals[0], "reported_vitals");
  assert.equal(vital.title, "Nhiệt độ: 36.8 °C");
  assert.deepEqual(vital.details, [{ key: "measured_at", label: "Thời điểm", value: "Sáng nay" }]);

  const conflict = formatScribeItem(draft.structured_payload.conflicts[0], "conflicts");
  assert.equal(conflict.badges[0].label, "Triệu chứng");
});

test("reminders cannot be toggled; conflicts and booking details can be toggled when fresh", async () => {
  const { controller, getState } = setupHarness();
  await controller.generate({ forceRegenerate: false });

  assert.equal(controller.toggleItem("uq1"), false);
  assert.equal(controller.toggleItem("ub1"), true);
  assert.equal(controller.toggleItem("cf1"), true);
  assert.equal(controller.toggleItem("f1"), true);
  assert.equal(getState().selectedIds.uq1, undefined);
  assert.equal(getState().selectedIds.ub1, true);
  assert.equal(getState().selectedIds.cf1, true);
  assert.equal(getState().selectedIds.f1, undefined);
});

test("freshness handling: NEW_MESSAGES usable, CHANGED/edited/deleted/UNVERIFIED block selection", async () => {
  const newMsgDraft = makeFullDraft({
    freshness: "NEW_MESSAGES",
    new_messages: [{ text: "Em mới bị thêm đau họng", role: "PATIENT", created_at: "2026-12-28T01:05:00Z" }],
  });
  assert.equal(canUseDraft(newMsgDraft), true);
  assert.equal(getFreshnessNotice(newMsgDraft).blocked, false);

  const changedDraft = makeFullDraft({
    freshness: "CHANGED",
    sources: [
      { ref: "m1", text: "Nội dung đã sửa", role: "PATIENT", created_at: "2026-12-28T01:00:00Z", status: "EDITED" },
      { ref: "m2", text: "old text", role: "DOCTOR", created_at: "2026-12-28T01:01:00Z", status: "DELETED" },
    ],
  });
  assert.equal(canUseDraft(changedDraft), false);
  assert.equal(getFreshnessNotice(changedDraft).blocked, true);

  const resolved = resolveItemSources({ sources: ["m1", "m2", "m99"] }, changedDraft.sources);
  assert.equal(resolved[0].statusLabel, "Đã sửa");
  assert.equal(resolved[1].text, "Tin nhắn này đã bị xóa.");
  assert.equal(resolved[2].status, "MISSING");

  const contradictory = makeFullDraft({
    freshness: "CURRENT",
    sources: [{ ref: "m1", text: "", role: "PATIENT", created_at: null, status: "DELETED" }],
  });
  assert.equal(canUseDraft(contradictory), false);

  const hChanged = setupHarness({ getImpl: () => ({ data: { request_id: 77, status: "SUCCEEDED", draft: changedDraft } }) });
  await hChanged.controller.generate({ forceRegenerate: false });
  assert.equal(hChanged.controller.toggleItem("f1"), false);

  const hUnverified = setupHarness({
    getImpl: () => ({ data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft({ freshness: "UNVERIFIED" }) } }),
  });
  await hUnverified.controller.generate({ forceRegenerate: false });
  assert.equal(hUnverified.controller.toggleItem("f1"), false);
});

test("refreshing same draft preserves prior manual item selections and locks on refresh error", async () => {
  let step = 0;
  const { controller, getState } = setupHarness({
    getImpl: () => {
      step += 1;
      if (step === 3) {
        const err = new Error("Network Error");
        err.isAxiosError = true;
        throw err;
      }
      return {
        data: {
          request_id: 77,
          status: "SUCCEEDED",
          draft: makeFullDraft({
            freshness: step === 2 ? "NEW_MESSAGES" : "CURRENT",
            new_messages: step === 2 ? [{ text: "Tin mới", role: "PATIENT", created_at: "2026-12-28T01:10:00Z" }] : [],
          }),
        },
      };
    },
  });

  await controller.generate({ forceRegenerate: false });
  controller.toggleItem("f1");
  controller.toggleItem("ub1");

  await controller.refreshDraft();
  assert.equal(getState().draft.freshness, "NEW_MESSAGES");
  assert.equal(getState().selectedIds.f1, undefined);
  assert.equal(getState().selectedIds.ub1, true);

  await controller.refreshDraft();
  assert.equal(getState().freshnessCheckFailed, true);
  assert.equal(controller.toggleItem("f2"), false);
});

test("dismiss calls POST dismiss endpoint and keeps draft intact on failure", async () => {
  let shouldFail = true;
  const { controller, calls, getState } = setupHarness({
    postImpl: (url) => {
      if (url.endsWith("/dismiss/")) {
        if (shouldFail) throw { response: { status: 500, data: {} } };
        return { status: 204, data: "" };
      }
      return { status: 200, data: { request_id: 77, status: "SUCCEEDED" } };
    },
  });

  await controller.generate({ forceRegenerate: false });
  assert.equal(await controller.dismiss(), false);
  assert.equal(getState().draft.status, "READY");
  assert.equal(getState().selectedIds.f1, true);

  shouldFail = false;
  assert.equal(await controller.dismiss(), true);
  assert.equal(calls.post.at(-1).url, "/appointments/101/note-drafts/501/dismiss/");
  assert.equal(getState().phase, "dismissed");
  assert.deepEqual(getState().selectedIds, {});
});

test("definitive 4xx clears pending key; FAILED request stops polling with Vietnamese message", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let attempt = 0;
  const { controller, calls, getState } = setupHarness({
    postImpl: () => {
      attempt += 1;
      if (attempt === 1) throw { response: { status: 403, data: { detail: "SENSITIVE RAW DETAIL" } } };
      return { status: 202, data: { request_id: 95, status: "QUEUED", error_code: null } };
    },
    getImpl: () => ({ data: { request_id: 95, status: "FAILED", error_code: "unreliable_output" } }),
  });

  assert.equal(await controller.generate({ forceRegenerate: false }), false);
  const rejectedKey = calls.post[0].config.headers["Idempotency-Key"];
  assert.doesNotMatch(getState().errorMessage, /SENSITIVE RAW DETAIL/);

  await controller.generate({ forceRegenerate: false });
  assert.notEqual(calls.post[1].config.headers["Idempotency-Key"], rejectedKey);
  assert.equal(getState().phase, "failed");
  assert.equal(getState().errorCode, "unreliable_output");
  assert.match(getState().errorMessage, /đáng tin cậy/);
  await advancePolls(t);
  assert.equal(calls.get.length, 1);
});

test("wrong scope denies generate and dismiss calls", async () => {
  const { controller, calls, getState } = setupHarness();
  controller.configure({ user: PATIENT, appointment: PENDING_APPT, token: "tok-pat" });
  controller.setVisibility({ modalOpen: true, appActive: true });

  assert.equal(getState().allowed, false);
  assert.equal(await controller.generate({ forceRegenerate: false }), false);
  assert.equal(await controller.dismiss(), false);
  assert.equal(calls.post.length, 0);
});

test("empty structured payload shows no groups and zero selectable items", () => {
  const empty = {
    findings: [],
    medication_history: [],
    relevant_history: [],
    allergies: [],
    reported_vitals: [],
    unconfirmed_booking_details: [],
    unanswered_questions: [],
    conflicts: [],
  };
  assert.deepEqual(getVisibleGroups(empty), []);
  assert.deepEqual(buildDefaultSelections(empty), {});
  assert.deepEqual(getSelectionCounts(empty, {}), { selected: 0, total: 0 });
});

test("closing modal during in-flight POST aborts and preserves Idempotency-Key for retry", async () => {
  const postDeferred = createDeferred();
  const { controller, calls, getState } = setupHarness({ postImpl: () => postDeferred.promise });

  const pending = controller.generate({ forceRegenerate: false });
  assert.equal(calls.post.length, 1);
  controller.setVisibility({ modalOpen: false });
  assert.equal(calls.post[0].config.signal.aborted, true);

  postDeferred.resolve({ status: 202, data: { request_id: 77, status: "QUEUED" } });
  assert.equal(await pending, false);
  assert.equal(getState().requestId, null);

  controller.setVisibility({ modalOpen: true });
  await controller.generate();
  assert.equal(calls.post[1].config.headers["Idempotency-Key"], calls.post[0].config.headers["Idempotency-Key"]);
});

test("timeout and error phases allow regenerate/retry instead of being blocked by live request status", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let getCount = 0;
  let postCount = 0;
  const { controller, calls, getState } = setupHarness({
    postImpl: () => {
      postCount += 1;
      return { status: 202, data: { request_id: postCount === 1 ? 77 : 78, status: "QUEUED" } };
    },
    getImpl: () => {
      getCount += 1;
      if (getCount <= MAX_POLL_ATTEMPTS) return { data: { request_id: 77, status: "PROCESSING" } };
      if (getCount === MAX_POLL_ATTEMPTS + 1) {
        const err = new Error("Network Error");
        err.isAxiosError = true;
        throw err;
      }
      return { data: { request_id: 78, status: "SUCCEEDED", draft: makeFullDraft({ id: 601, version_number: 2 }) } };
    },
  });

  await controller.generate({ forceRegenerate: false });
  await advancePolls(t, MAX_POLL_ATTEMPTS - 1);
  assert.equal(getState().phase, "timeout");

  assert.equal(await controller.resumePolling(), false);
  assert.equal(getState().phase, "error");

  assert.equal(await controller.generate({ forceRegenerate: true }), true);
  assert.equal(calls.post.length, 2);
  assert.deepEqual(calls.post[1].body, { force_regenerate: true });
  assert.equal(getState().phase, "ready");
  assert.equal(getState().draft.id, 601);
});

test("dismiss during in-flight poll aborts poll so stale response cannot resurrect draft", async () => {
  const pollDeferred = createDeferred();
  let getCall = 0;
  const { controller, calls, getState } = setupHarness({
    postImpl: (url) =>
      url.endsWith("/dismiss/")
        ? { status: 204, data: "" }
        : { status: 202, data: { request_id: 77, status: "QUEUED" } },
    getImpl: () => {
      getCall += 1;
      if (getCall === 1) {
        return { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } };
      }
      return pollDeferred.promise;
    },
  });

  await controller.generate({ forceRegenerate: false });
  const refreshPromise = controller.refreshDraft();
  await settle();
  assert.equal(calls.get.length, 2);

  assert.equal(await controller.dismiss(), true);
  assert.equal(calls.get[1].config.signal.aborted, true);
  assert.equal(getState().phase, "dismissed");

  pollDeferred.resolve({ data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } });
  assert.equal(await refreshPromise, false);
  assert.equal(getState().phase, "dismissed");
  assert.equal(getState().draft.status, "DISMISSED");
});

test("failed regenerate keeps freshnessCheckFailed locked on unverified draft", async () => {
  let getCall = 0;
  let postCall = 0;
  const { controller, getState } = setupHarness({
    postImpl: () => {
      postCall += 1;
      if (postCall === 2) {
        throw { response: { status: 409, data: { error_code: "GENERATION_IN_PROGRESS", detail: "RAW INTERNAL" } } };
      }
      return { status: 202, data: { request_id: 77, status: "QUEUED" } };
    },
    getImpl: () => {
      getCall += 1;
      if (getCall === 2) {
        const err = new Error("Network Error");
        err.isAxiosError = true;
        throw err;
      }
      return { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } };
    },
  });

  await controller.generate({ forceRegenerate: false });
  await controller.refreshDraft();
  assert.equal(getState().freshnessCheckFailed, true);
  assert.equal(controller.toggleItem("f1"), false);

  assert.equal(await controller.generate({ forceRegenerate: true }), false);
  assert.equal(getState().freshnessCheckFailed, true);
  assert.equal(controller.toggleItem("f1"), false);
  assert.match(getState().errorMessage, /Đang có yêu cầu/);
  assert.doesNotMatch(getState().errorMessage, /RAW INTERNAL/);
});

test("APPROVED draft is read-only: no default selections, cannot toggle or dismiss", async () => {
  const { controller, calls, getState } = setupHarness({
    getImpl: () => ({
      data: {
        request_id: 77,
        status: "SUCCEEDED",
        draft: makeFullDraft({ status: "APPROVED" }),
      },
    }),
  });

  await controller.generate({ forceRegenerate: false });
  assert.equal(getState().draft.status, "APPROVED");
  assert.deepEqual(getState().selectedIds, {});
  assert.equal(canUseDraft(getState().draft), false);
  assert.equal(controller.toggleItem("f1"), false);
  assert.equal(await controller.dismiss(), false);
  assert.equal(calls.post.length, 1);
});

test("actual backend error codes map to safe Vietnamese messages without leaking raw body", async () => {
  const { controller, getState } = setupHarness({
    getImpl: () => ({ data: { request_id: 77, status: "FAILED", error_code: "EMPTY_SOURCES" } }),
  });
  await controller.generate({ forceRegenerate: false });
  assert.match(getState().errorMessage, /Chưa có tin nhắn hoặc lý do đặt lịch/);

  const hUnknown = setupHarness({
    postImpl: () => {
      throw { response: { status: 400, data: { detail: "secret raw traceback" } } };
    },
  });
  await hUnknown.controller.generate({ forceRegenerate: false });
  assert.doesNotMatch(hUnknown.getState().errorMessage, /secret raw traceback/);
});

test("all Scribe POST/GET/dismiss requests pass explicit finite timeout and keep abort + retry key", async () => {
  let postAttempt = 0;
  const { controller, calls } = setupHarness({
    postImpl: (url) => {
      if (url.endsWith("/dismiss/")) return { status: 204, data: "" };
      postAttempt += 1;
      if (postAttempt === 1) {
        const err = new Error("timeout of 15000ms exceeded");
        err.code = "ECONNABORTED";
        throw err;
      }
      return { status: 202, data: { request_id: 77, status: "QUEUED" } };
    },
  });

  assert.equal(await controller.generate({ forceRegenerate: false }), false);
  assert.equal(calls.post[0].config.timeout, 15000);
  assert.equal(calls.post[0].config.signal.aborted, false);
  const timedOutKey = calls.post[0].config.headers["Idempotency-Key"];

  assert.equal(await controller.generate({ forceRegenerate: false }), true);
  assert.equal(calls.post[1].config.headers["Idempotency-Key"], timedOutKey);
  assert.equal(calls.post[1].config.timeout, 15000);
  assert.equal(calls.get[0].config.timeout, 15000);
  assert.equal(calls.get[0].config.signal.aborted, false);

  assert.equal(await controller.dismiss(), true);
  assert.equal(calls.post[2].config.timeout, 15000);
  assert.equal(calls.post[2].config.signal.aborted, false);
});

test("401/403/404 on refresh (including reopen poll) discards cached draft, selections, request state and stops polling", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  for (const status of [401, 403, 404]) {
    let getCount = 0;
    const { controller, calls, getState } = setupHarness({
      getImpl: () => {
        getCount += 1;
        if (getCount === 1) {
          return { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } };
        }
        throw { response: { status, data: { detail: "Sensitive or raw detail" } } };
      },
    });

    await controller.generate({ forceRegenerate: false });
    assert.equal(getState().draft.id, 501);
    assert.equal(getState().selectedIds.f1, true);

    // Simulate closing and reopening modal triggering poll on reopen.
    controller.setVisibility({ modalOpen: false });
    controller.setVisibility({ modalOpen: true });
    await settle();

    const state = getState();
    assert.equal(state.phase, "error");
    assert.equal(state.draft, null);
    assert.deepEqual(state.selectedIds, {});
    assert.equal(state.requestId, null);
    assert.equal(state.requestStatus, null);
    assert.equal(state.checkingFreshness, false);
    assert.equal(state.freshnessCheckFailed, false);
    await advancePolls(t);
    assert.equal(calls.get.length, 2);
    assert.doesNotMatch(state.errorMessage, /Sensitive or raw detail/);
  }
});

test("403 on dismiss discards cached draft and request state; 403 on generate without draft keeps retry UX", async () => {
  const hDismiss = setupHarness({
    postImpl: (url) => {
      if (url.endsWith("/dismiss/")) {
        throw { response: { status: 403, data: { detail: "denied" } } };
      }
      return { status: 202, data: { request_id: 77, status: "QUEUED" } };
    },
  });
  await hDismiss.controller.generate({ forceRegenerate: false });
  assert.equal(await hDismiss.controller.dismiss(), false);
  assert.equal(hDismiss.getState().draft, null);
  assert.deepEqual(hDismiss.getState().selectedIds, {});
  assert.equal(hDismiss.getState().requestId, null);
  assert.equal(hDismiss.getState().phase, "error");

  const hNoDraft = setupHarness({
    postImpl: () => {
      throw { response: { status: 403, data: { detail: "denied" } } };
    },
  });
  assert.equal(await hNoDraft.controller.generate({ forceRegenerate: false }), false);
  assert.equal(hNoDraft.getState().phase, "error");
  assert.equal(hNoDraft.getState().pendingRetryForceRegenerate, null);
  assert.match(hNoDraft.getState().errorMessage, /quyền/);
});

test("buildAppliedSymptomsText formats grouped applicable items with r1 booking time and excludes unanswered questions", () => {
  const draft = makeFullDraft();
  const selected = {
    ...buildDefaultSelections(draft.structured_payload),
    ub1: true,
    cf1: true,
    uq1: true,
  };

  assert.deepEqual(
    getSelectedApplicableItemIds(draft.structured_payload, selected),
    ["cf1", "ub1", "f1", "f2", "med1", "rh1", "al1", "vt1"],
  );

  const text = buildAppliedSymptomsText(draft, selected);
  assert.match(text, /Triệu chứng:\n- Đau đầu \(Thời gian: 4 ngày; Diễn biến: Tăng nhẹ buổi tối\)/);
  assert.match(text, /Triệu chứng phủ nhận:\n- Sốt$/m);
  assert.match(text, /Thuốc đã sử dụng:\n- Paracetamol \(Đã dùng; Liều dùng: 500mg; Đáp ứng: Đỡ nhẹ\)/);
  assert.match(text, /Tiền sử liên quan:\n- Rối loạn tiền đình \(Đối tượng: Mẹ; Thời điểm: 5 năm\)/);
  assert.match(text, /Dị ứng:\n- Penicillin \(Phản ứng: Nổi mẩn\)/);
  assert.match(text, /Chỉ số bệnh nhân cung cấp:\n- Nhiệt độ: 36\.8 °C \(Thời điểm: Sáng nay\)/);
  assert.ok(text.includes(formatSourceTimestamp("2026-12-27T08:00:00Z", { includeYear: true })));
  assert.match(text, /Thông tin khi đặt lịch \(lúc đặt lịch .+\):\n- \[Triệu chứng\] Đau nửa đầu từ tuần trước/);
  assert.match(text, /Cần xác minh:\n- \[Triệu chứng\] Thời gian đau đầu 4 ngày và từ tuần trước/);
  assert.doesNotMatch(text, /chưa trả lời về buồn nôn/);

  // Fallback to appointment.created_at when r1 has null timestamp.
  const noR1Time = makeFullDraft({
    sources: draft.sources.map((s) => (s.ref === "r1" ? { ...s, created_at: null } : s)),
  });
  const fallbackText = buildAppliedSymptomsText(noR1Time, { ub1: true }, { appointmentCreatedAt: "2026-12-26T09:30:00Z" });
  assert.ok(fallbackText.includes(formatSourceTimestamp("2026-12-26T09:30:00Z", { includeYear: true })));
});

test("markDraftApproved and syncDraftConflict update only matching draft and abort in-flight poll", async () => {
  const pollDeferred = createDeferred();
  let getCount = 0;
  const { controller, calls, getState } = setupHarness({
    getImpl: () => {
      getCount += 1;
      if (getCount === 1) return { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } };
      return pollDeferred.promise;
    },
  });

  await controller.generate({ forceRegenerate: false });
  assert.equal(controller.syncDraftConflict(999, "source_changed"), false);
  assert.equal(getState().draft.freshness, "CURRENT");

  const refreshPromise = controller.refreshDraft();
  await settle();
  assert.equal(controller.syncDraftConflict(501, "source_changed"), true);
  assert.equal(calls.get[1].config.signal.aborted, true);
  assert.equal(getState().draft.freshness, "CHANGED");
  assert.equal(controller.syncDraftConflict(501, "new_messages"), false);
  assert.equal(getState().draft.freshness, "CHANGED");

  pollDeferred.resolve({ data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } });
  await refreshPromise;
  assert.equal(getState().draft.freshness, "CHANGED");

  assert.equal(controller.markDraftApproved(999), false);
  assert.equal(controller.markDraftApproved(501), true);
  assert.equal(getState().draft.status, "APPROVED");
  assert.deepEqual(getState().selectedIds, {});

  // Still-PENDING appointment allows generating a new draft after APPROVED.
  assert.equal(await controller.generate({ forceRegenerate: false }), true);
  assert.equal(calls.post.length, 2);
});

test("markDraftApproved and syncDraftConflict do not interfere with ongoing regeneration; source_changed masks sources and draft_unavailable clears stale draft", async () => {
  const v2Post = createDeferred();
  const v2Poll = createDeferred();
  let postCall = 0;
  let getCall = 0;
  const { controller, calls, getState } = setupHarness({
    postImpl: () => {
      postCall += 1;
      return postCall === 1
        ? { status: 202, data: { request_id: 77, status: "QUEUED" } }
        : v2Post.promise;
    },
    getImpl: () => {
      getCall += 1;
      if (getCall === 1) return { data: { request_id: 77, status: "SUCCEEDED", draft: makeFullDraft() } };
      return v2Poll.promise;
    },
  });

  await controller.generate({ forceRegenerate: false });

  // While v2 POST is submitting, v1 sync/approve must be ignored without aborting v2.
  const regen = controller.generate({ forceRegenerate: true });
  assert.equal(controller.syncDraftConflict(501, "source_changed"), false);
  assert.equal(controller.markDraftApproved(501), false);
  assert.equal(calls.post[1].config.signal.aborted, false);

  v2Post.resolve({ status: 202, data: { request_id: 78, status: "QUEUED" } });
  await settle();
  // While v2 poll is in flight, v1 sync/approve must still be ignored without aborting v2 poll.
  assert.equal(controller.syncDraftConflict(501, "draft_unavailable"), false);
  assert.equal(controller.markDraftApproved(501), false);
  assert.equal(calls.get[1].config.signal.aborted, false);

  v2Poll.resolve({ data: { request_id: 78, status: "SUCCEEDED", draft: makeFullDraft({ id: 502, version_number: 2 }) } });
  await regen;
  assert.equal(getState().draft.id, 502);

  // source_changed masks cached source text immediately so deleted text cannot be shown.
  assert.equal(controller.syncDraftConflict(502, "source_changed"), true);
  assert.equal(getState().draft.freshness, "CHANGED");
  assert.deepEqual(getState().draft.sources, []);
  assert.equal(canUseDraft(getState().draft), false);

  // draft_unavailable clears stale READY draft so it cannot be reapplied.
  assert.equal(controller.syncDraftConflict(502, "draft_unavailable"), true);
  assert.equal(getState().phase, "error");
  assert.equal(getState().draft, null);
  assert.deepEqual(getState().selectedIds, {});
});
