import assert from "node:assert/strict";
import test from "node:test";

import {
  MAX_BACKEND_INT,
  MAX_BACKEND_PK,
  buildMedicinePayload,
  createInitialMedicineForm,
  createMedicineSubmitController,
  extractApiErrorMessage,
  isDefinitiveWriteRejection,
  mergeCreatedPrescriptionDetail,
  validateMedicineForm,
} from "../MedicineForm.js";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

test("#3: initial form has no stored quantity and resets consistently across consecutive medicines", () => {
  const med1Form = createInitialMedicineForm({ id: 10, name: "Paracetamol" });
  assert.equal("quantity" in med1Form, false);
  assert.equal(validateMedicineForm(med1Form).displayQuantity, "14");
  assert.deepEqual(buildMedicinePayload(med1Form).payload, {
    medicine: 10,
    dose: 1,
    frequency: 2,
    duration_day: 7,
    quantity: 14,
    instruction: "AFTER_MEAL",
  });

  const med2Form = createInitialMedicineForm({ id: 20, name: "Amoxicillin" });
  assert.equal(validateMedicineForm(med2Form).displayQuantity, "14");
  assert.equal(buildMedicinePayload(med2Form).payload.quantity, 14);
});

test("#3: clearing any field or entering non-positive/decimal/garbage invalidates displayQuantity and blocks submit", () => {
  const base = createInitialMedicineForm({ id: 10 });
  for (const field of ["dose", "frequency", "duration_day"]) {
    const val = validateMedicineForm({ ...base, [field]: "" });
    assert.equal(val.valid, false);
    assert.equal(val.displayQuantity, "—");
    assert.equal(buildMedicinePayload({ ...base, [field]: "" }).ok, false);
  }
  for (const bad of ["0", "-2", "1.5", "2,5", "1e2", "2abc", "+1", "   "]) {
    assert.equal(validateMedicineForm({ ...base, dose: bad }).valid, false);
  }
});

test("#3: 32-bit int limit for qty/fields vs BigAutoField safe positive int for medicine PK", () => {
  const base = createInitialMedicineForm({ id: 2147483648 });
  assert.equal(buildMedicinePayload(base).ok, true);
  assert.equal(buildMedicinePayload(base).payload.medicine, 2147483648);
  assert.equal(
    buildMedicinePayload(createInitialMedicineForm({ id: MAX_BACKEND_PK })).ok,
    true,
  );

  // Exact 32-bit max allowed for dose/quantity
  const exactMax = buildMedicinePayload({
    ...base,
    dose: String(MAX_BACKEND_INT),
    frequency: "1",
    duration_day: "1",
  });
  assert.equal(exactMax.ok, true);
  assert.equal(exactMax.payload.quantity, MAX_BACKEND_INT);

  // Field overflow & product overflow rejected
  assert.equal(
    buildMedicinePayload({ ...base, dose: String(MAX_BACKEND_INT + 1) }).ok,
    false,
  );
  const productOverflow = validateMedicineForm({
    ...base,
    dose: "10000",
    frequency: "10000",
    duration_day: "100",
  });
  assert.equal(productOverflow.valid, false);
  assert.equal(productOverflow.displayQuantity, "—");
  assert.ok(productOverflow.errors.quantity);
});

test("#4: classifies only definitive 4xx (excluding 408) as write rejection; 504/5xx/408/network stay uncertain", async () => {
  for (const status of [400, 403, 404, 409, 422]) {
    assert.equal(isDefinitiveWriteRejection({ response: { status } }), true);
  }
  for (const status of [408, 500, 502, 503, 504]) {
    assert.equal(isDefinitiveWriteRejection({ response: { status } }), false);
  }
  assert.equal(isDefinitiveWriteRejection(new Error("timeout")), false);

  for (const err of [
    Object.assign(new Error("Gateway Timeout"), { response: { status: 504 } }),
    Object.assign(new Error("Server Error"), { response: { status: 500 } }),
    Object.assign(new Error("Request Timeout"), { response: { status: 408 } }),
    new Error("Network Error"),
  ]) {
    let postCalls = 0;
    const ctrl = createMedicineSubmitController({
      postMedicine: async () => {
        postCalls += 1;
        throw err;
      },
      fetchPrescription: async () => ({ data: { id: 99, details: [] } }),
    });
    const form = createInitialMedicineForm({ id: 10 });
    const res = await ctrl.submit({ prescriptionId: 99, form });
    assert.equal(res.errorType, "write_uncertain");
    assert.equal(ctrl.getState().phase, "write_uncertain");

    const retryPost = await ctrl.submit({ prescriptionId: 99, form });
    assert.equal(retryPost.ignored, true);
    assert.equal(retryPost.reason, "write_uncertain");
    assert.equal(postCalls, 1);
  }
});

test("#4: blocks leaving while POST is in flight and prevents rapid double-click duplicate POST", async () => {
  const postD = deferred();
  let postCalls = 0;
  let getCalls = 0;
  const ctrl = createMedicineSubmitController({
    postMedicine: async () => {
      postCalls += 1;
      return postD.promise;
    },
    fetchPrescription: async () => {
      getCalls += 1;
      return { data: { id: 99, details: [{ id: 501, medicine: { id: 10 } }] } };
    },
  });

  const form = createInitialMedicineForm({ id: 10 });
  assert.equal(ctrl.canLeave(), true);
  const first = ctrl.submit({ prescriptionId: 99, form });

  // While submitting: UI leave guard blocks Back/Close, and double-click is ignored
  assert.equal(ctrl.canLeave(), false);
  const second = await ctrl.submit({ prescriptionId: 99, form });
  assert.equal(second.ignored, true);
  assert.equal(second.reason, "in_flight");
  assert.equal(postCalls, 1);

  postD.resolve({ data: { id: 501, medicine: { id: 10, name: "Para" } } });
  const res = await first;
  assert.equal(res.ok, true);
  assert.equal(ctrl.canLeave(), true);
  assert.equal(postCalls, 1);
  assert.equal(getCalls, 1);
});

test("#4: real unmount or context change during submitting suppresses late callbacks/GET and still blocks duplicate pair POST", async () => {
  const postD = deferred();
  let postCalls = 0;
  let getCalls = 0;
  let updatedCalls = 0;
  let successCalls = 0;
  let stateChangesAfterUnmount = 0;
  let unmounted = false;

  const ctrl = createMedicineSubmitController({
    postMedicine: async () => {
      postCalls += 1;
      return postD.promise;
    },
    fetchPrescription: async () => {
      getCalls += 1;
      return { data: { id: 99, details: [] } };
    },
    onPrescriptionUpdated: () => {
      updatedCalls += 1;
    },
    onSuccess: () => {
      successCalls += 1;
    },
    onStateChange: () => {
      if (unmounted) stateChangesAfterUnmount += 1;
    },
  });

  const form = createInitialMedicineForm({ id: 10 });
  const pending = ctrl.submit({
    prescriptionId: 99,
    form,
    currentPrescription: { id: 99, details: [] },
  });

  // Real unmount (unlike Back button) invalidates even while submitting
  unmounted = true;
  ctrl.invalidate();

  // If somehow still mounted and reopened for same pending pair, duplicate POST is blocked
  unmounted = false;
  ctrl.open({ prescriptionId: 99, medicineId: 10 });
  assert.equal((await ctrl.submit({ prescriptionId: 99, form })).ignored, true);
  assert.equal(postCalls, 1);

  // Simulate unmounted state when stale POST finally resolves
  unmounted = true;
  ctrl.invalidate();
  postD.resolve({ data: { id: 601, medicine: { id: 10, name: "Para" } } });
  const staleRes = await pending;
  assert.equal(staleRes.stale, true);
  assert.equal(updatedCalls, 0);
  assert.equal(getCalls, 0);
  assert.equal(successCalls, 0);
  assert.equal(stateChangesAfterUnmount, 0);
});

test("#4: GET 200 after timeout without medicine keeps uncertain lock across back/reopen until medicine is confirmed", async () => {
  let postCalls = 0;
  let getCalls = 0;
  let successCalls = 0;
  let serverDetails = [];

  const ctrl = createMedicineSubmitController({
    postMedicine: async () => {
      postCalls += 1;
      throw Object.assign(new Error("504"), { response: { status: 504 } });
    },
    fetchPrescription: async () => {
      getCalls += 1;
      return { data: { id: 99, details: serverDetails } };
    },
    onSuccess: () => {
      successCalls += 1;
    },
  });

  const form = createInitialMedicineForm({ id: 10 });
  await ctrl.submit({ prescriptionId: 99, form });
  assert.equal(ctrl.getState().phase, "write_uncertain");

  // Back out and reopen same (prescriptionId, medicineId) -> still locked uncertain!
  assert.equal(ctrl.invalidate(), true);
  ctrl.open({ prescriptionId: 99, medicineId: 10 });
  assert.equal(ctrl.getState().phase, "write_uncertain");
  const blockedAfterReopen = await ctrl.submit({ prescriptionId: 99, form });
  assert.equal(blockedAfterReopen.ignored, true);
  assert.equal(postCalls, 1);

  // Opening a different medicine works normally
  ctrl.open({ prescriptionId: 99, medicineId: 20 });
  assert.equal(ctrl.getState().phase, "idle");

  // Reopen uncertain medicine -> GET 200 without medicine does NOT claim saved or reopen POST
  ctrl.open({ prescriptionId: 99, medicineId: 10 });
  const getEmpty = await ctrl.retryReload({
    prescriptionId: 99,
    medicineId: 10,
  });
  assert.equal(getEmpty.ok, false);
  assert.equal(getEmpty.saved, false);
  assert.equal(getEmpty.foundInPrescription, false);
  assert.equal(ctrl.getState().phase, "write_uncertain");
  assert.equal(successCalls, 0);
  assert.equal(postCalls, 1);
  assert.equal(getCalls, 1);

  // Even after back/reopen again, still blocked from re-POSTing
  ctrl.invalidate();
  ctrl.open({ prescriptionId: 99, medicineId: 10 });
  assert.equal((await ctrl.submit({ prescriptionId: 99, form })).ignored, true);
  assert.equal(postCalls, 1);

  // Once GET 200 confirms medicine is present -> reconciles cleanly
  serverDetails = [{ id: 700, medicine: { id: 10, name: "Para" } }];
  const getConfirmed = await ctrl.retryReload({
    prescriptionId: 99,
    medicineId: 10,
  });
  assert.equal(getConfirmed.ok, true);
  assert.equal(getConfirmed.saved, true);
  assert.equal(getConfirmed.reconciled, true);
  assert.equal(successCalls, 1);
  assert.equal(postCalls, 1);
  assert.equal(getCalls, 2);
});

test("#4: POST 201 then GET fails -> merges created detail with id, blocks re-POST across reopen, retry runs GET only", async () => {
  let postCalls = 0;
  let getCalls = 0;
  let updatedPrescription = { id: 99, details: [] };
  let failGet = true;

  const ctrl = createMedicineSubmitController({
    postMedicine: async () => {
      postCalls += 1;
      return {
        data: {
          id: 501,
          medicine: 10,
          quantity: 14,
          instruction: "AFTER_MEAL",
        },
      };
    },
    fetchPrescription: async () => {
      getCalls += 1;
      if (failGet) throw new Error("GET timeout");
      return {
        data: {
          id: 99,
          details: [{ id: 501, medicine: { id: 10, name: "Para" } }],
        },
      };
    },
    onPrescriptionUpdated: (p) => {
      updatedPrescription = p;
    },
  });

  const form = createInitialMedicineForm({ id: 10 });
  const res = await ctrl.submit({
    prescriptionId: 99,
    form,
    currentPrescription: updatedPrescription,
    selectedMedicine: { id: 10, name: "Para" },
  });
  assert.equal(res.saved, true);
  assert.equal(res.errorType, "reload");
  assert.equal(updatedPrescription.details.length, 1);
  assert.deepEqual(updatedPrescription.details[0].medicine, {
    id: 10,
    name: "Para",
  });

  // Reopen still blocks re-POST
  ctrl.invalidate();
  ctrl.open({ prescriptionId: 99, medicineId: 10 });
  assert.equal(ctrl.getState().phase, "saved_reload_failed");
  assert.equal((await ctrl.submit({ prescriptionId: 99, form })).ignored, true);
  assert.equal(postCalls, 1);

  failGet = false;
  const ok = await ctrl.retryReload({ prescriptionId: 99, medicineId: 10 });
  assert.equal(ok.ok, true);
  assert.equal(postCalls, 1);
  assert.equal(getCalls, 2);
});

test("#4: definitive 400 rejection allows editing and resubmitting", async () => {
  let postCalls = 0;
  const ctrl = createMedicineSubmitController({
    postMedicine: async () => {
      postCalls += 1;
      if (postCalls === 1) {
        throw Object.assign(new Error("400"), {
          response: { status: 400, data: { err: "Không đủ số lượng tồn kho" } },
        });
      }
      return { data: { id: 502, medicine: { id: 10, name: "Para" } } };
    },
    fetchPrescription: async () => ({
      data: { id: 99, details: [{ id: 502 }] },
    }),
  });

  const form = createInitialMedicineForm({ id: 10 });
  const first = await ctrl.submit({ prescriptionId: 99, form });
  assert.equal(first.errorType, "write");
  assert.equal(first.error, "Không đủ số lượng tồn kho");
  assert.equal(ctrl.getState().phase, "idle");

  const second = await ctrl.submit({
    prescriptionId: 99,
    form: { ...form, duration_day: "2" },
  });
  assert.equal(second.ok, true);
  assert.equal(postCalls, 2);
});

test("helpers: mergeCreatedPrescriptionDetail deduplicates and extractApiErrorMessage handles DRF formats", () => {
  const base = { id: 1, details: [{ id: 10, medicine: { id: 1, name: "A" } }] };
  const merged = mergeCreatedPrescriptionDetail(
    base,
    { id: 11, medicine: 2 },
    { id: 2, name: "B" },
  );
  assert.equal(merged.details.length, 2);
  assert.equal(
    mergeCreatedPrescriptionDetail(merged, { id: 11, medicine: 2 }).details
      .length,
    2,
  );
  assert.equal(
    extractApiErrorMessage({ response: { data: { err: ["Lỗi A"] } } }),
    "Lỗi A",
  );
  assert.equal(
    extractApiErrorMessage({ response: { data: { detail: "Not found." } } }),
    "Not found.",
  );
});
