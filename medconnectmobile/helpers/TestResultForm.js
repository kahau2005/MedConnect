export const ALLOWED_RESULT_TYPES = [
  "BLOOD",
  "URINE",
  "XRAY",
  "ULTRASOUND",
  "OTHER",
];

export function parseTestResultRows(resultData) {
  if (
    !resultData ||
    typeof resultData !== "object" ||
    Array.isArray(resultData)
  ) {
    return [];
  }
  return Object.entries(resultData).map(([key, value], index) => ({
    id: `existing-${index}-${key}`,
    key: String(key),
    value: value === null || value === undefined ? "" : String(value),
  }));
}

export function validateTestResultRows(rows) {
  const safeRows = Array.isArray(rows) ? rows : [];
  const errors = [];
  const rowErrors = {};
  const seenKeyToFirstRow = new Map();
  const duplicateRowIdSet = new Set();
  const entries = [];

  const ensureRowError = (rowKey, lineNumber) => {
    if (!rowErrors[rowKey]) {
      rowErrors[rowKey] = {
        lineNumber,
        keyError: null,
        valueError: null,
        messages: [],
      };
    }
    return rowErrors[rowKey];
  };

  safeRows.forEach((row, index) => {
    const lineNumber = index + 1;
    const rowKey = row?.id != null ? String(row.id) : String(index);
    const trimmedKey = String(row?.key ?? "").trim();
    const trimmedValue = String(row?.value ?? "").trim();

    // Completely blank row (e.g. default initial row when doctor only enters conclusion)
    if (trimmedKey === "" && trimmedValue === "") {
      return;
    }

    let rowHasError = false;

    if (trimmedKey === "") {
      rowHasError = true;
      const msg = "Thiếu tên chỉ số.";
      const entry = ensureRowError(rowKey, lineNumber);
      entry.keyError = msg;
      entry.messages.push(msg);
      errors.push(`Dòng ${lineNumber}: ${msg}`);
    } else if (trimmedValue === "") {
      rowHasError = true;
      const msg = "Thiếu giá trị chỉ số.";
      const entry = ensureRowError(rowKey, lineNumber);
      entry.valueError = msg;
      entry.messages.push(msg);
      errors.push(`Dòng ${lineNumber}: ${msg}`);
    }

    if (trimmedKey !== "") {
      if (seenKeyToFirstRow.has(trimmedKey)) {
        rowHasError = true;
        const firstRow = seenKeyToFirstRow.get(trimmedKey);
        const msg = `Tên chỉ số "${trimmedKey}" bị trùng với dòng ${firstRow.lineNumber}.`;
        const entry = ensureRowError(rowKey, lineNumber);
        entry.keyError = msg;
        entry.messages.push(msg);
        errors.push(`Dòng ${lineNumber}: ${msg}`);
        duplicateRowIdSet.add(firstRow.rowKey);
        duplicateRowIdSet.add(rowKey);
      } else {
        seenKeyToFirstRow.set(trimmedKey, { lineNumber, rowKey });
      }
    }

    if (!rowHasError) {
      entries.push([trimmedKey, trimmedValue]);
    }
  });

  const valid = errors.length === 0;
  return {
    valid,
    resultData: valid ? Object.fromEntries(entries) : null,
    indicatorCount: entries.length,
    errors,
    rowErrors,
    duplicateRowIds: Array.from(duplicateRowIdSet),
  };
}

export function buildTestResultPayload({ resultType, rows, conclusion }) {
  const safeType = resultType || "OTHER";
  if (!ALLOWED_RESULT_TYPES.includes(safeType)) {
    const error = "Loại xét nghiệm không hợp lệ.";
    return {
      ok: false,
      payload: null,
      errors: [error],
      error,
      rowErrors: {},
      duplicateRowIds: [],
    };
  }

  const rowValidation = validateTestResultRows(rows);
  if (!rowValidation.valid) {
    return {
      ok: false,
      payload: null,
      errors: rowValidation.errors,
      error: rowValidation.errors.join("\n"),
      rowErrors: rowValidation.rowErrors,
      duplicateRowIds: rowValidation.duplicateRowIds,
    };
  }

  const normalizedConclusion =
    typeof conclusion === "string" ? conclusion.trim() : "";
  if (rowValidation.indicatorCount === 0 && normalizedConclusion === "") {
    const error =
      "Vui lòng nhập ít nhất một chỉ số xét nghiệm hoặc kết luận của bác sĩ.";
    return {
      ok: false,
      payload: null,
      errors: [error],
      error,
      rowErrors: {},
      duplicateRowIds: [],
    };
  }

  return {
    ok: true,
    payload: {
      result_type: safeType,
      result_data: rowValidation.resultData,
      conclusion: typeof conclusion === "string" ? conclusion : "",
    },
    errors: [],
    error: null,
    rowErrors: {},
    duplicateRowIds: [],
  };
}
