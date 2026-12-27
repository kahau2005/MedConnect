import { describe, expect, test } from "bun:test";
import {
  formatCurrencyVnd,
  formatServiceTestResult,
  getAppointmentCounterpartDisplay,
  getInstructionLabel,
  getResultTypeLabel,
  getStatusConfig,
} from "../appointmentDisplay.js";

describe("#10 Patient test result display formatting", () => {
  test("formats multiple services independently with type, indicators, conclusion, and missing state", () => {
    const services = [
      {
        id: 1,
        service: { name: "Tổng phân tích máu" },
        test_result: {
          result_type: "BLOOD",
          result_data: { " Hồng cầu ": " 4.8 ", WBC: "6.5" },
          conclusion: " Các chỉ số trong giới hạn bình thường. ",
        },
      },
      {
        id: 2,
        service: { name: "X-quang ngực" },
        test_result: {
          result_type: "XRAY",
          result_data: {},
          conclusion: "Phổi sáng, không thấy tổn thương.",
        },
      },
      {
        id: 3,
        service: { name: "Siêu âm bụng" },
        test_result: null,
      },
    ];

    const views = services.map((svc) => formatServiceTestResult(svc));

    expect(views[0]).toEqual({
      hasResult: true,
      typeLabel: "Xét nghiệm máu",
      indicators: [
        { key: "Hồng cầu", value: "4.8" },
        { key: "WBC", value: "6.5" },
      ],
      conclusion: "Các chỉ số trong giới hạn bình thường.",
      emptyLabel: null,
    });

    expect(views[1]).toEqual({
      hasResult: true,
      typeLabel: "X-quang",
      indicators: [],
      conclusion: "Phổi sáng, không thấy tổn thương.",
      emptyLabel: null,
    });

    expect(views[2]).toEqual({
      hasResult: false,
      typeLabel: null,
      indicators: [],
      conclusion: null,
      emptyLabel: "Chưa có kết quả xét nghiệm",
    });
  });

  test("handles conclusion-only result when result_data is null or contains blank rows", () => {
    const formatted = formatServiceTestResult({
      service: { name: "Siêu âm tuyến giáp" },
      test_result: {
        result_type: "ULTRASOUND",
        result_data: null,
        conclusion: "Không có nhân giáp.",
      },
    });

    expect(formatted.hasResult).toBe(true);
    expect(formatted.typeLabel).toBe("Siêu âm");
    expect(formatted.indicators).toEqual([]);
    expect(formatted.conclusion).toBe("Không có nhân giáp.");
  });

  test("handles prototype-named result_type and empty object safely", () => {
    expect(getResultTypeLabel("toString")).toBe("toString");
    expect(getResultTypeLabel("__proto__")).toBe("__proto__");
    expect(getResultTypeLabel(null)).toBe("Khác");

    expect(formatServiceTestResult({ test_result: {} })).toEqual({
      hasResult: false,
      typeLabel: null,
      indicators: [],
      conclusion: null,
      emptyLabel: "Chưa có kết quả xét nghiệm",
    });
  });

  test("handles result_type-only result with no indicators and no conclusion", () => {
    expect(
      formatServiceTestResult({
        test_result: {
          result_type: "URINE",
          result_data: {},
          conclusion: "   ",
        },
      }),
    ).toEqual({
      hasResult: true,
      typeLabel: "Xét nghiệm nước tiểu",
      indicators: [],
      conclusion: null,
      emptyLabel: null,
    });
  });
});

describe("#14 Appointment counterpart display for doctor and patient", () => {
  test("distinguishes two appointments of the same doctor with different patient IDs in doctor mode", () => {
    const doctorInfo = { first_name: "Nguyễn", last_name: "An" };
    const apptA = { id: 10, user: 101, doctor: 5, doctor_info: doctorInfo };
    const apptB = { id: 11, user: 202, doctor: 5, doctor_info: doctorInfo };

    const displayA = getAppointmentCounterpartDisplay(apptA, true);
    const displayB = getAppointmentCounterpartDisplay(apptB, true);

    expect(displayA).toEqual({
      title: "Bệnh nhân #101",
      roleLabel: "Bệnh nhân",
    });
    expect(displayB).toEqual({
      title: "Bệnh nhân #202",
      roleLabel: "Bệnh nhân",
    });
    expect(displayA.title).not.toBe(displayB.title);
    expect(displayA.title).not.toContain("Nguyễn An");
  });

  test("preserves doctor display in patient mode with ID fallback", () => {
    const withInfo = getAppointmentCounterpartDisplay(
      {
        id: 10,
        user: 101,
        doctor: 5,
        doctor_info: { first_name: "Trần", last_name: "Bình" },
      },
      false,
    );
    expect(withInfo).toEqual({ title: "Trần Bình", roleLabel: "Bác sĩ" });

    const withoutInfo = getAppointmentCounterpartDisplay(
      { id: 11, user: 101, doctor: 5 },
      false,
    );
    expect(withoutInfo).toEqual({ title: "Bác sĩ ID: 5", roleLabel: "Bác sĩ" });
  });

  test("uses optional patient_info name when present and handles missing patient ID safely", () => {
    const withPatientInfo = getAppointmentCounterpartDisplay(
      {
        id: 12,
        user: 303,
        patient_info: { id: 303, first_name: "Lê", last_name: "Minh" },
      },
      true,
    );
    expect(withPatientInfo).toEqual({
      title: "Lê Minh (#303)",
      roleLabel: "Bệnh nhân",
    });

    const missingPatient = getAppointmentCounterpartDisplay({ id: 13 }, true);
    expect(missingPatient).toEqual({
      title: "Bệnh nhân không xác định",
      roleLabel: "Bệnh nhân",
    });
  });

  test("shows treating doctor instead of own patient ID when a doctor views their own booking as a patient", () => {
    const ownBooking = {
      id: 99,
      user: 5,
      doctor: 12,
      doctor_info: { first_name: "Trần", last_name: "Bình" },
    };

    expect(getAppointmentCounterpartDisplay(ownBooking, true, 5)).toEqual({
      title: "Trần Bình",
      roleLabel: "Bác sĩ",
    });
  });
});

describe("Appointment display helpers", () => {
  test("maps appointment statuses including both canceled spellings and unknown fallback", () => {
    expect(getStatusConfig("SCHEDULED").label).toBe("Sắp tới");
    expect(getStatusConfig("PENDING").label).toBe("Đang khám");
    expect(getStatusConfig("COMPLETED").label).toBe("Hoàn thành");
    expect(getStatusConfig("CANCELED").label).toBe("Đã hủy");
    expect(getStatusConfig("CANCELLED").label).toBe("Đã hủy");
    expect(getStatusConfig("CUSTOM").label).toBe("CUSTOM");
  });

  test("maps prescription instruction enums with safe fallback", () => {
    expect(getInstructionLabel("AFTER_MEAL")).toBe("Sau ăn");
    expect(getInstructionLabel("BEFORE_MEAL")).toBe("Trước ăn");
    expect(getInstructionLabel("OTHER")).toBe("OTHER");
    expect(getInstructionLabel(null)).toBe("");
  });

  test("formats VND currency amounts rounded to nearest integer", () => {
    expect(formatCurrencyVnd(150000)).toMatch(/150[.,]000đ$/);
    expect(formatCurrencyVnd(1999.6)).toMatch(/2[.,]000đ$/);
  });
});
