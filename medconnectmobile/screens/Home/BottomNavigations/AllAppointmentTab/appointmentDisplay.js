import { parseTestResultRows } from "../../../../helpers/TestResultForm";

export const RESULT_TYPE_LABELS = {
  BLOOD: "Xét nghiệm máu",
  URINE: "Xét nghiệm nước tiểu",
  XRAY: "X-quang",
  ULTRASOUND: "Siêu âm",
  OTHER: "Khác",
};

export const getResultTypeLabel = (resultType) => {
  if (typeof resultType === "string") {
    const trimmed = resultType.trim();
    if (Object.prototype.hasOwnProperty.call(RESULT_TYPE_LABELS, trimmed)) {
      return RESULT_TYPE_LABELS[trimmed];
    }
    if (trimmed !== "") {
      return trimmed;
    }
  }
  return "Khác";
};

export const formatServiceTestResult = (serviceItem) => {
  const testResult = serviceItem?.test_result;
  if (!testResult || typeof testResult !== "object") {
    return {
      hasResult: false,
      typeLabel: null,
      indicators: [],
      conclusion: null,
      emptyLabel: "Chưa có kết quả xét nghiệm",
    };
  }

  const indicators = parseTestResultRows(testResult.result_data)
    .map(({ key, value }) => ({
      key: key.trim(),
      value: value.trim(),
    }))
    .filter((row) => row.key !== "" || row.value !== "");

  const conclusion =
    typeof testResult.conclusion === "string" &&
    testResult.conclusion.trim() !== ""
      ? testResult.conclusion.trim()
      : null;

  const hasResultType =
    typeof testResult.result_type === "string" &&
    testResult.result_type.trim() !== "";

  if (indicators.length === 0 && !conclusion && !hasResultType) {
    return {
      hasResult: false,
      typeLabel: null,
      indicators: [],
      conclusion: null,
      emptyLabel: "Chưa có kết quả xét nghiệm",
    };
  }

  return {
    hasResult: true,
    typeLabel: getResultTypeLabel(testResult.result_type),
    indicators,
    conclusion,
    emptyLabel: null,
  };
};

const getObjectDisplayName = (obj) => {
  if (!obj || typeof obj !== "object") return "";
  const fullFromParts = `${obj.first_name ?? ""} ${obj.last_name ?? ""}`.trim();
  if (fullFromParts) return fullFromParts;
  if (typeof obj.full_name === "string" && obj.full_name.trim() !== "") {
    return obj.full_name.trim();
  }
  if (typeof obj.username === "string" && obj.username.trim() !== "") {
    return obj.username.trim();
  }
  return "";
};

export const getAppointmentCounterpartDisplay = (
  item,
  isDoctorMode,
  currentUserId = null,
) => {
  const isViewingOwnBookingAsPatient =
    currentUserId != null &&
    item?.user != null &&
    typeof item.user !== "object" &&
    String(item.user) === String(currentUserId);

  if (!isDoctorMode || isViewingOwnBookingAsPatient) {
    const doctorName = getObjectDisplayName(item?.doctor_info);
    if (doctorName) {
      return { title: doctorName, roleLabel: "Bác sĩ" };
    }
    return {
      title: item?.doctor != null ? `Bác sĩ ID: ${item.doctor}` : "Bác sĩ",
      roleLabel: "Bác sĩ",
    };
  }

  const patientObj =
    item?.patient_info ??
    item?.user_info ??
    (typeof item?.user === "object" && item.user !== null ? item.user : null);

  const patientId =
    patientObj?.id ??
    (typeof item?.user !== "object" && item?.user != null ? item.user : null);

  const patientName = getObjectDisplayName(patientObj);
  if (patientName) {
    const hasId = patientId != null && String(patientId).trim() !== "";
    return {
      title: hasId ? `${patientName} (#${patientId})` : patientName,
      roleLabel: "Bệnh nhân",
    };
  }

  if (patientId != null && String(patientId).trim() !== "") {
    return {
      title: `Bệnh nhân #${patientId}`,
      roleLabel: "Bệnh nhân",
    };
  }

  return {
    title: "Bệnh nhân không xác định",
    roleLabel: "Bệnh nhân",
  };
};

export const formatCurrencyVnd = (amount) =>
  `${Math.round(amount).toLocaleString("vi-VN")}đ`;

export const getInstructionLabel = (val) => {
  switch (val) {
    case "AFTER_MEAL":
      return "Sau ăn";
    case "BEFORE_MEAL":
      return "Trước ăn";
    default:
      return val || "";
  }
};

export const getStatusConfig = (status) => {
  switch (status) {
    case "SCHEDULED":
      return { label: "Sắp tới", bg: "#EBF4FF", text: "#0066FF" };
    case "PENDING":
      return { label: "Đang khám", bg: "#FFF7E6", text: "#FF9800" };
    case "COMPLETED":
      return { label: "Hoàn thành", bg: "#E8FBF4", text: "#00D084" };
    case "CANCELLED":
    case "CANCELED":
      return { label: "Đã hủy", bg: "#FEF2F2", text: "#EF4444" };
    default:
      return { label: status, bg: "#F3F4F6", text: "#374151" };
  }
};
