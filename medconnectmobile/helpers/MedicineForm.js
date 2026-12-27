export const MAX_BACKEND_INT = 2147483647; // Signed 32-bit integer (Django IntegerField)
export const MAX_BACKEND_PK = Number.MAX_SAFE_INTEGER; // BigAutoField safe positive integer
export const MEDICINE_REQUEST_TIMEOUT_MS = 15000;
export const DEFAULT_INSTRUCTION = "AFTER_MEAL";
export const ALLOWED_INSTRUCTIONS = ["AFTER_MEAL", "BEFORE_MEAL"];

const FIELD_LABELS = {
  dose: "Mỗi lần uống",
  frequency: "Số lần/ngày",
  duration_day: "Số ngày uống",
  quantity: "Tổng số lượng",
  medicine: "Thuốc",
};

const UNCERTAIN_WRITE_MSG =
  "Không rõ thuốc đã được lưu hay chưa do lỗi kết nối, quá thời gian chờ hoặc lỗi máy chủ. Hệ thống không tự gửi lại để tránh trùng thuốc và trừ kho hai lần. Vui lòng tải lại đơn thuốc để kiểm tra hoặc thoát về danh sách đơn.";

const UNCERTAIN_NOT_FOUND_MSG =
  "Đã tải lại đơn thuốc nhưng chưa thấy thuốc này trong danh sách. Yêu cầu trước vẫn có thể đang xử lý nên hệ thống giữ khóa gửi lại trong phiên này để tránh trùng thuốc và trừ kho hai lần. Bạn có thể tải lại lần nữa hoặc thoát về danh sách đơn.";

export function createInitialMedicineForm(medicine = null) {
  return {
    medicine: medicine?.id ?? null,
    dose: "1",
    frequency: "2",
    duration_day: "7",
    instruction: DEFAULT_INSTRUCTION,
  };
}

export function parsePositiveInt(
  rawValue,
  label = "Giá trị",
  maxValue = MAX_BACKEND_INT,
) {
  if (rawValue === null || rawValue === undefined) {
    return {
      ok: false,
      value: null,
      error: `Vui lòng nhập ${label.toLowerCase()}.`,
    };
  }
  const trimmed = String(rawValue).trim();
  if (trimmed === "") {
    return {
      ok: false,
      value: null,
      error: `Vui lòng nhập ${label.toLowerCase()}.`,
    };
  }
  if (!/^\d+$/.test(trimmed)) {
    return {
      ok: false,
      value: null,
      error: `${label} phải là số nguyên dương.`,
    };
  }
  const parsed = BigInt(trimmed);
  if (parsed < 1n) {
    return {
      ok: false,
      value: null,
      error: `${label} phải là số nguyên dương (>= 1).`,
    };
  }
  if (parsed > BigInt(maxValue)) {
    return {
      ok: false,
      value: null,
      error: `${label} vượt quá giới hạn cho phép (${maxValue}).`,
    };
  }
  return { ok: true, value: Number(parsed), error: null };
}

export function parsePositiveBackendInt(rawValue, label = "Giá trị") {
  return parsePositiveInt(rawValue, label, MAX_BACKEND_INT);
}

export function validateMedicineForm(form) {
  const safeForm = form || {};
  const errors = {};

  const doseRes = parsePositiveBackendInt(safeForm.dose, FIELD_LABELS.dose);
  if (!doseRes.ok) errors.dose = doseRes.error;

  const freqRes = parsePositiveBackendInt(
    safeForm.frequency,
    FIELD_LABELS.frequency,
  );
  if (!freqRes.ok) errors.frequency = freqRes.error;

  const durationRes = parsePositiveBackendInt(
    safeForm.duration_day,
    FIELD_LABELS.duration_day,
  );
  if (!durationRes.ok) errors.duration_day = durationRes.error;

  const medRes = parsePositiveInt(
    safeForm.medicine,
    FIELD_LABELS.medicine,
    MAX_BACKEND_PK,
  );
  if (!medRes.ok) errors.medicine = "Thuốc được chọn không hợp lệ.";

  const instruction = safeForm.instruction || DEFAULT_INSTRUCTION;
  if (!ALLOWED_INSTRUCTIONS.includes(instruction)) {
    errors.instruction = "Thời điểm uống thuốc không hợp lệ.";
  }

  let quantity = null;
  if (doseRes.ok && freqRes.ok && durationRes.ok) {
    const total =
      BigInt(doseRes.value) * BigInt(freqRes.value) * BigInt(durationRes.value);
    if (total > BigInt(MAX_BACKEND_INT)) {
      errors.quantity = `Tổng số lượng vượt quá giới hạn cho phép (${MAX_BACKEND_INT}).`;
    } else {
      quantity = Number(total);
    }
  }

  const errorKeys = Object.keys(errors);
  const valid = errorKeys.length === 0 && quantity !== null;
  return {
    valid,
    values: valid
      ? {
          medicine: medRes.value,
          dose: doseRes.value,
          frequency: freqRes.value,
          duration_day: durationRes.value,
          quantity,
          instruction,
        }
      : null,
    displayQuantity: quantity !== null ? String(quantity) : "—",
    errors,
    firstError: errorKeys.length > 0 ? errors[errorKeys[0]] : null,
  };
}

export function buildMedicinePayload(form) {
  const validation = validateMedicineForm(form);
  if (!validation.valid || !validation.values) {
    return {
      ok: false,
      error: validation.firstError || "Dữ liệu thuốc không hợp lệ.",
      errors: validation.errors,
    };
  }
  return { ok: true, payload: validation.values, errors: {} };
}

export function isDefinitiveWriteRejection(error) {
  const status = error?.response?.status;
  return (
    Number.isInteger(status) && status >= 400 && status < 500 && status !== 408
  );
}

export function extractApiErrorMessage(error, fallback = "Không xác định!") {
  const data = error?.response?.data;
  if (data) {
    if (typeof data === "string" && data.trim() !== "") return data.trim();
    const errData = data.err;
    if (Array.isArray(errData) && errData.length > 0) return String(errData[0]);
    if (typeof errData === "string" && errData.trim() !== "")
      return errData.trim();
    if (typeof data.detail === "string" && data.detail.trim() !== "")
      return data.detail.trim();
    if (typeof data === "object") {
      for (const key of Object.keys(data)) {
        const val = data[key];
        if (Array.isArray(val) && val.length > 0) return `${key}: ${val[0]}`;
        if (typeof val === "string" && val.trim() !== "")
          return `${key}: ${val.trim()}`;
      }
    }
  }
  if (typeof error?.message === "string" && error.message.trim() !== "") {
    return error.message.trim();
  }
  return fallback;
}

export function hasMedicineInPrescription(prescription, medicineId) {
  if (!prescription || medicineId == null) return false;
  const details = Array.isArray(prescription.details)
    ? prescription.details
    : [];
  return details.some((item) => {
    const itemMedId =
      item?.medicine && typeof item.medicine === "object"
        ? item.medicine.id
        : item?.medicine;
    return itemMedId != null && Number(itemMedId) === Number(medicineId);
  });
}

export function mergeCreatedPrescriptionDetail(
  prescription,
  createdDetail,
  fallbackMedicine = null,
) {
  if (!prescription || !createdDetail || createdDetail.id == null) {
    return prescription;
  }
  const existingDetails = Array.isArray(prescription.details)
    ? prescription.details
    : [];
  if (
    existingDetails.some((item) => Number(item.id) === Number(createdDetail.id))
  ) {
    return prescription;
  }
  let normalizedDetail = createdDetail;
  if (!createdDetail.medicine || typeof createdDetail.medicine !== "object") {
    const medId = createdDetail.medicine ?? fallbackMedicine?.id ?? null;
    if (medId != null) {
      normalizedDetail = {
        ...createdDetail,
        medicine: {
          id: Number(medId),
          name: fallbackMedicine?.name || "Thuốc",
        },
      };
    }
  }
  return {
    ...prescription,
    details: [...existingDetails, normalizedDetail],
  };
}

const INITIAL_SUBMIT_STATE = {
  phase: "idle", // "idle" | "submitting" | "saved_reload_failed" | "reloading" | "write_uncertain" | "completed"
  busy: false,
  saved: false,
  errorType: null, // null | "validation" | "write" | "write_uncertain" | "reload"
  errorMessage: null,
  createdDetail: null,
};

const getPairKey = (prescriptionId, medicineId) =>
  prescriptionId != null && medicineId != null
    ? `${prescriptionId}:${medicineId}`
    : null;

export function createMedicineSubmitController({
  postMedicine,
  fetchPrescription,
  onPrescriptionUpdated,
  onSuccess,
  onStateChange,
}) {
  let sessionId = 0;
  let state = { ...INITIAL_SUBMIT_STATE };
  let activePairKey = null;
  let activeSubmitPairKey = null;
  const pairLocks = new Map();
  const inFlightPairs = new Set();

  const setState = (next) => {
    state = { ...state, ...next };
    onStateChange?.({ ...state });
  };

  const canLeave = () => state.phase !== "submitting";

  const lockActiveSubmittingPair = () => {
    if (state.phase === "submitting" && activeSubmitPairKey) {
      pairLocks.set(activeSubmitPairKey, {
        phase: "write_uncertain",
        saved: false,
        errorType: "write_uncertain",
        errorMessage: UNCERTAIN_WRITE_MSG,
        createdDetail: null,
      });
    }
  };

  const open = ({ prescriptionId, medicineId } = {}) => {
    const pairKey = getPairKey(prescriptionId, medicineId);
    if (state.phase === "submitting" && pairKey === activePairKey) return;
    lockActiveSubmittingPair();
    sessionId += 1;
    activePairKey = pairKey;
    const locked = pairKey ? pairLocks.get(pairKey) : null;
    state = locked
      ? { ...INITIAL_SUBMIT_STATE, ...locked, busy: false }
      : { ...INITIAL_SUBMIT_STATE };
    onStateChange?.({ ...state });
  };

  const reset = () => {
    sessionId += 1;
    activePairKey = null;
    activeSubmitPairKey = null;
    pairLocks.clear();
    state = { ...INITIAL_SUBMIT_STATE };
    onStateChange?.({ ...state });
  };

  const invalidate = () => {
    lockActiveSubmittingPair();
    sessionId += 1;
    activeSubmitPairKey = null;
    return true;
  };

  const submit = async ({
    prescriptionId,
    form,
    currentPrescription,
    selectedMedicine,
  }) => {
    if (state.busy) return { ok: false, ignored: true, reason: "in_flight" };
    if (state.saved)
      return { ok: false, ignored: true, reason: "already_saved" };
    if (state.phase === "write_uncertain") {
      return { ok: false, ignored: true, reason: "write_uncertain" };
    }
    if (!prescriptionId) {
      const errorMessage = "Không xác định được đơn thuốc.";
      setState({ errorType: "validation", errorMessage });
      return { ok: false, errorType: "validation", error: errorMessage };
    }

    const built = buildMedicinePayload(form);
    if (!built.ok) {
      setState({ errorType: "validation", errorMessage: built.error });
      return {
        ok: false,
        errorType: "validation",
        error: built.error,
        errors: built.errors,
      };
    }

    const pairKey = getPairKey(prescriptionId, built.payload.medicine);
    if (pairKey && inFlightPairs.has(pairKey)) {
      return { ok: false, ignored: true, reason: "in_flight" };
    }

    const mySession = sessionId;
    activePairKey = pairKey;
    activeSubmitPairKey = pairKey;
    if (pairKey) inFlightPairs.add(pairKey);
    setState({
      phase: "submitting",
      busy: true,
      errorType: null,
      errorMessage: null,
    });

    let postRes;
    try {
      postRes = await postMedicine(prescriptionId, built.payload);
    } catch (postError) {
      if (pairKey) inFlightPairs.delete(pairKey);
      if (activeSubmitPairKey === pairKey) activeSubmitPairKey = null;
      if (isDefinitiveWriteRejection(postError)) {
        if (pairKey) pairLocks.delete(pairKey);
        if (mySession !== sessionId) return { ok: false, stale: true };
        const errorMessage = extractApiErrorMessage(
          postError,
          "Không thể lưu thuốc vào đơn.",
        );
        setState({
          phase: "idle",
          busy: false,
          saved: false,
          errorType: "write",
          errorMessage,
        });
        return {
          ok: false,
          saved: false,
          errorType: "write",
          error: errorMessage,
        };
      }

      const lockState = {
        phase: "write_uncertain",
        saved: false,
        errorType: "write_uncertain",
        errorMessage: UNCERTAIN_WRITE_MSG,
        createdDetail: null,
      };
      if (pairKey) pairLocks.set(pairKey, lockState);
      if (mySession !== sessionId) return { ok: false, stale: true };
      setState({ ...lockState, busy: false });
      return {
        ok: false,
        saved: false,
        errorType: "write_uncertain",
        error: UNCERTAIN_WRITE_MSG,
      };
    }

    if (pairKey) inFlightPairs.delete(pairKey);
    if (activeSubmitPairKey === pairKey) activeSubmitPairKey = null;
    const createdDetail = postRes?.data ?? null;

    if (mySession !== sessionId) {
      if (pairKey) {
        pairLocks.set(pairKey, {
          phase: "saved_reload_failed",
          saved: true,
          errorType: "reload",
          errorMessage: "Đã lưu thuốc nhưng chưa tải lại danh sách đơn thuốc.",
          createdDetail,
        });
      }
      return { ok: false, stale: true, saved: true };
    }

    if (currentPrescription && createdDetail && createdDetail.id != null) {
      onPrescriptionUpdated?.(
        mergeCreatedPrescriptionDetail(
          currentPrescription,
          createdDetail,
          selectedMedicine,
        ),
      );
    }

    setState({ saved: true, createdDetail });

    try {
      const getRes = await fetchPrescription(prescriptionId);
      if (mySession !== sessionId)
        return { ok: false, stale: true, saved: true };
      const nextPrescription = getRes?.data ?? getRes;
      if (pairKey) pairLocks.delete(pairKey);
      onPrescriptionUpdated?.(nextPrescription);
      setState({
        phase: "completed",
        busy: false,
        saved: true,
        errorType: null,
        errorMessage: null,
      });
      onSuccess?.();
      return { ok: true, saved: true, prescription: nextPrescription };
    } catch (getError) {
      const errorMessage = extractApiErrorMessage(
        getError,
        "Không thể tải lại danh sách đơn thuốc.",
      );
      const lockState = {
        phase: "saved_reload_failed",
        saved: true,
        errorType: "reload",
        errorMessage,
        createdDetail,
      };
      if (pairKey) pairLocks.set(pairKey, lockState);
      if (mySession !== sessionId)
        return { ok: false, stale: true, saved: true };
      setState({ ...lockState, busy: false });
      return {
        ok: false,
        saved: true,
        errorType: "reload",
        error: errorMessage,
      };
    }
  };

  const retryReload = async ({ prescriptionId, medicineId }) => {
    if (state.busy) return { ok: false, ignored: true, reason: "in_flight" };
    if (
      state.phase !== "saved_reload_failed" &&
      state.phase !== "write_uncertain"
    ) {
      return { ok: false, ignored: true, reason: "invalid_phase" };
    }
    if (!prescriptionId) {
      return {
        ok: false,
        errorType: "reload",
        error: "Không xác định được đơn thuốc.",
      };
    }

    const pairKey = getPairKey(prescriptionId, medicineId);
    const mySession = sessionId;
    const wasSaved = state.saved;
    setState({
      phase: "reloading",
      busy: true,
      errorType: null,
      errorMessage: null,
    });

    try {
      const getRes = await fetchPrescription(prescriptionId);
      if (mySession !== sessionId)
        return { ok: false, stale: true, saved: wasSaved };
      const nextPrescription = getRes?.data ?? getRes;
      onPrescriptionUpdated?.(nextPrescription);

      if (wasSaved || hasMedicineInPrescription(nextPrescription, medicineId)) {
        if (pairKey) pairLocks.delete(pairKey);
        setState({
          phase: "completed",
          busy: false,
          saved: true,
          errorType: null,
          errorMessage: null,
        });
        onSuccess?.();
        return {
          ok: true,
          saved: true,
          reconciled: true,
          prescription: nextPrescription,
        };
      }

      // GET 200 but medicine is not in details: do NOT claim saved and do NOT reopen POST.
      const lockState = {
        phase: "write_uncertain",
        saved: false,
        errorType: "write_uncertain",
        errorMessage: UNCERTAIN_NOT_FOUND_MSG,
        createdDetail: null,
      };
      if (pairKey) pairLocks.set(pairKey, lockState);
      setState({ ...lockState, busy: false });
      return {
        ok: false,
        saved: false,
        reconciled: false,
        foundInPrescription: false,
        errorType: "write_uncertain",
        error: UNCERTAIN_NOT_FOUND_MSG,
        prescription: nextPrescription,
      };
    } catch (getError) {
      if (mySession !== sessionId)
        return { ok: false, stale: true, saved: wasSaved };
      const errorMessage = extractApiErrorMessage(
        getError,
        "Không thể tải lại danh sách đơn thuốc.",
      );
      const lockState = {
        phase: wasSaved ? "saved_reload_failed" : "write_uncertain",
        saved: wasSaved,
        errorType: "reload",
        errorMessage,
        createdDetail: state.createdDetail,
      };
      if (pairKey) pairLocks.set(pairKey, lockState);
      setState({ ...lockState, busy: false });
      return {
        ok: false,
        saved: wasSaved,
        errorType: "reload",
        error: errorMessage,
      };
    }
  };

  return {
    getState: () => ({ ...state }),
    canLeave,
    open,
    reset,
    invalidate,
    submit,
    retryReload,
  };
}
