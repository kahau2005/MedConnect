export const DEFAULT_API_ERROR_MESSAGE = "Đã xảy ra lỗi. Vui lòng thử lại.";

const NETWORK_ERROR_MESSAGE =
  "Không thể kết nối đến máy chủ. Vui lòng kiểm tra mạng và thử lại.";
const TIMEOUT_ERROR_MESSAGE = "Yêu cầu quá thời gian chờ. Vui lòng thử lại.";
const RATE_LIMIT_ERROR_MESSAGE =
  "Bạn thao tác quá nhanh. Vui lòng thử lại sau ít phút.";
const SERVER_ERROR_MESSAGE = "Máy chủ đang gặp sự cố. Vui lòng thử lại sau.";

const RESERVED_ERROR_KEYS = new Set(["err", "detail", "non_field_errors"]);
const MAX_NESTED_DEPTH = 4;

const isHtmlResponse = (value) =>
  typeof value === "string" &&
  /^\s*<(!doctype|html|head|body|title|h1|p|div|pre)\b/i.test(value);

const firstNonEmptyString = (value, depth = 0) => {
  if (depth > MAX_NESTED_DEPTH || value == null) return null;

  if (typeof value === "string") {
    const trimmed = value.trim();
    if (trimmed === "" || isHtmlResponse(trimmed)) return null;
    return trimmed;
  }

  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }

  if (Array.isArray(value)) {
    for (const item of value) {
      const nested = firstNonEmptyString(item, depth + 1);
      if (nested) return nested;
    }
    return null;
  }

  if (typeof value === "object") {
    for (const key of Object.keys(value)) {
      const nested = firstNonEmptyString(value[key], depth + 1);
      if (nested) return nested;
    }
  }

  return null;
};

const isGenericAxiosStatusMessage = (message) =>
  /^Request failed with status code \d+$/i.test(message);

export function extractApiErrorMessage(
  error,
  fallback = DEFAULT_API_ERROR_MESSAGE,
) {
  if (!error) return fallback;

  if (!error.response) {
    const rawMsg =
      typeof error.message === "string" ? error.message.trim() : "";
    if (
      error.code === "ECONNABORTED" ||
      error.code === "ETIMEDOUT" ||
      /timeout/i.test(rawMsg)
    ) {
      return TIMEOUT_ERROR_MESSAGE;
    }
    if (error.isAxiosError || error.request || rawMsg === "Network Error") {
      return NETWORK_ERROR_MESSAGE;
    }
    if (rawMsg !== "" && !isGenericAxiosStatusMessage(rawMsg)) {
      return rawMsg;
    }
    return fallback;
  }

  const { status, data } = error.response;
  const isServerError = typeof status === "number" && status >= 500;

  if (data != null) {
    if (typeof data === "string") {
      if (!isServerError && !isHtmlResponse(data) && data.trim() !== "") {
        return data.trim();
      }
    } else if (Array.isArray(data)) {
      const arrayMsg = firstNonEmptyString(data);
      if (arrayMsg) return arrayMsg;
    } else if (typeof data === "object") {
      const errMsg = firstNonEmptyString(data.err);
      if (errMsg) return errMsg;

      const detailMsg = firstNonEmptyString(data.detail);
      if (detailMsg) return detailMsg;

      const nonFieldMsg = firstNonEmptyString(data.non_field_errors);
      if (nonFieldMsg) return nonFieldMsg;

      for (const key of Object.keys(data)) {
        if (RESERVED_ERROR_KEYS.has(key)) continue;
        const fieldMsg = firstNonEmptyString(data[key]);
        if (fieldMsg) return `${key}: ${fieldMsg}`;
      }
    }
  }

  if (status === 429) return RATE_LIMIT_ERROR_MESSAGE;
  if (isServerError) return SERVER_ERROR_MESSAGE;

  const rawMsg = typeof error.message === "string" ? error.message.trim() : "";
  if (rawMsg !== "" && !isGenericAxiosStatusMessage(rawMsg)) {
    return rawMsg;
  }

  return fallback;
}
