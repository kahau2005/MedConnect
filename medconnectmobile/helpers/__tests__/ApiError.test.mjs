import { describe, expect, test } from "bun:test";
import {
  DEFAULT_API_ERROR_MESSAGE,
  extractApiErrorMessage,
} from "../ApiError.js";

describe("extractApiErrorMessage", () => {
  test("extracts err array, err string, detail, non_field_errors, field errors, and plain string body", () => {
    expect(
      extractApiErrorMessage({
        response: { data: { err: ["Lỗi 1", "Lỗi 2"] } },
      }),
    ).toBe("Lỗi 1");
    expect(
      extractApiErrorMessage({ response: { data: { err: "  Lỗi cụ thể  " } } }),
    ).toBe("Lỗi cụ thể");
    expect(
      extractApiErrorMessage({ response: { data: { detail: "Not found." } } }),
    ).toBe("Not found.");
    expect(
      extractApiErrorMessage({
        response: { data: { non_field_errors: ["Sai tổ hợp."] } },
      }),
    ).toBe("Sai tổ hợp.");
    expect(
      extractApiErrorMessage({
        response: { data: { email: ["Email không hợp lệ."] } },
      }),
    ).toBe("email: Email không hợp lệ.");
    expect(
      extractApiErrorMessage({ response: { data: " Bad Request " } }),
    ).toBe("Bad Request");
  });

  test("classifies network and timeout errors clearly instead of generic fallback", () => {
    expect(
      extractApiErrorMessage({ isAxiosError: true, message: "Network Error" }),
    ).toContain("mạng");
    expect(
      extractApiErrorMessage({
        code: "ECONNABORTED",
        message: "timeout of 10000ms",
      }),
    ).toContain("thời gian chờ");
  });

  test("maps 429 and 5xx without body to clear Vietnamese messages", () => {
    expect(
      extractApiErrorMessage({ response: { status: 429, data: {} } }),
    ).toContain("quá nhanh");
    expect(
      extractApiErrorMessage({ response: { status: 503, data: null } }),
    ).toContain("Máy chủ");
  });

  test("falls back safely for null error or generic axios status text", () => {
    expect(extractApiErrorMessage(null)).toBe(DEFAULT_API_ERROR_MESSAGE);
    expect(
      extractApiErrorMessage({
        response: { status: 400, data: {} },
        message: "Request failed with status code 400",
      }),
    ).toBe(DEFAULT_API_ERROR_MESSAGE);
  });

  test("handles top-level array bodies and nested DRF field error objects without [object Object]", () => {
    expect(
      extractApiErrorMessage({
        response: { status: 400, data: ["Bad input"] },
      }),
    ).toBe("Bad input");
    expect(
      extractApiErrorMessage({
        response: {
          status: 400,
          data: { items: [{ name: ["Bắt buộc."] }] },
        },
      }),
    ).toBe("items: Bắt buộc.");
  });

  test("suppresses raw HTML/text bodies on 5xx and prefers server detail on 429 or empty err array", () => {
    expect(
      extractApiErrorMessage({
        response: {
          status: 502,
          data: "<html><body>Bad Gateway</body></html>",
        },
      }),
    ).toContain("Máy chủ");
    expect(
      extractApiErrorMessage({
        response: { status: 500, data: "Traceback (most recent call last):" },
      }),
    ).toContain("Máy chủ");
    expect(
      extractApiErrorMessage({
        response: { status: 429, data: { detail: "Thử lại sau 30 giây." } },
      }),
    ).toBe("Thử lại sau 30 giây.");
    expect(
      extractApiErrorMessage({
        response: { status: 400, data: { err: [], detail: "Chi tiết lỗi." } },
      }),
    ).toBe("Chi tiết lỗi.");
  });

  test("detects ETIMEDOUT and error.request network errors even without isAxiosError", () => {
    expect(
      extractApiErrorMessage({
        code: "ETIMEDOUT",
        message: "connect ETIMEDOUT",
      }),
    ).toContain("thời gian chờ");
    expect(
      extractApiErrorMessage({ request: {}, message: "offline" }),
    ).toContain("mạng");
  });
});
