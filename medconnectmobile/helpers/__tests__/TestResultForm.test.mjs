import assert from "node:assert/strict";
import test from "node:test";

import {
  buildTestResultPayload,
  parseTestResultRows,
  validateTestResultRows,
} from "../TestResultForm.js";

test("#9: trims valid indicator keys/values and builds serializer-compatible payload", () => {
  const built = buildTestResultPayload({
    resultType: "BLOOD",
    rows: [
      { id: "r1", key: "  WBC  ", value: " 7.5 " },
      { id: "r2", key: "RBC", value: "4.8" },
    ],
    conclusion: "Bình thường",
  });

  assert.equal(built.ok, true);
  assert.deepEqual(built.payload, {
    result_type: "BLOOD",
    result_data: { WBC: "7.5", RBC: "4.8" },
    conclusion: "Bình thường",
  });
});

test("#9: keeps X-ray conclusion-only flow with default blank row, while blocking completely empty submit", () => {
  // Default empty row + conclusion -> allowed (blank row ignored)
  const xrayOk = buildTestResultPayload({
    resultType: "XRAY",
    rows: [{ id: "r1", key: "", value: "" }],
    conclusion: "Không thấy tổn thương nhu mô phổi",
  });
  assert.equal(xrayOk.ok, true);
  assert.deepEqual(xrayOk.payload, {
    result_type: "XRAY",
    result_data: {},
    conclusion: "Không thấy tổn thương nhu mô phổi",
  });

  // Valid indicator + extra blank row -> allowed
  const withTrailingBlank = buildTestResultPayload({
    resultType: "BLOOD",
    rows: [
      { id: "r1", key: "WBC", value: "7.5" },
      { id: "r2", key: "   ", value: "   " },
    ],
    conclusion: "",
  });
  assert.equal(withTrailingBlank.ok, true);
  assert.deepEqual(withTrailingBlank.payload.result_data, { WBC: "7.5" });

  // Completely empty (blank rows AND blank conclusion) -> blocked!
  const allEmpty = buildTestResultPayload({
    resultType: "XRAY",
    rows: [{ id: "r1", key: "", value: "" }],
    conclusion: "   ",
  });
  assert.equal(allEmpty.ok, false);
  assert.equal(allEmpty.payload, null);

  const zeroRowsEmpty = buildTestResultPayload({
    resultType: "XRAY",
    rows: [],
    conclusion: "",
  });
  assert.equal(zeroRowsEmpty.ok, false);
});

test("#9: blocks duplicate indicator names after trim and reports exact conflicting lines", () => {
  const built = buildTestResultPayload({
    resultType: "BLOOD",
    rows: [
      { id: "r1", key: "WBC", value: "7.5" },
      { id: "r2", key: "  WBC  ", value: "8.2" },
    ],
    conclusion: "",
  });

  assert.equal(built.ok, false);
  assert.match(built.errors[0], /Dòng 2:.*"WBC".*dòng 1/);
  assert.deepEqual(built.duplicateRowIds.sort(), ["r1", "r2"]);
});

test("#9: blocks partial rows (missing name or missing value) and reports multiple per-row errors accurately", () => {
  const validation = validateTestResultRows([
    { id: "r1", key: "WBC", value: "7.5" },
    { id: "r2", key: "   ", value: "100" },
    { id: "r3", key: "Glucose", value: "   " },
    { id: "r4", key: " WBC ", value: "9.0" },
  ]);

  assert.equal(validation.valid, false);
  assert.equal(validation.resultData, null);
  assert.equal(validation.errors.length, 3);
  assert.match(validation.errors[0], /^Dòng 2:.*Thiếu tên chỉ số/);
  assert.match(validation.errors[1], /^Dòng 3:.*Thiếu giá trị chỉ số/);
  assert.match(validation.errors[2], /^Dòng 4:.*"WBC".*dòng 1/);
  assert.deepEqual(validation.duplicateRowIds.sort(), ["r1", "r4"]);
});

test("#9: handles prototype-named keys safely, rejects invalid result_type, and stringifies parsed values", () => {
  const validProto = buildTestResultPayload({
    resultType: "OTHER",
    rows: [
      { id: "r1", key: "toString", value: "1" },
      { id: "r2", key: "constructor", value: "2" },
    ],
    conclusion: "",
  });
  assert.equal(validProto.ok, true);
  assert.equal(validProto.payload.result_data.toString, "1");

  const dupProto = buildTestResultPayload({
    resultType: "OTHER",
    rows: [
      { id: "r1", key: "__proto__", value: "1" },
      { id: "r2", key: " __proto__ ", value: "2" },
    ],
    conclusion: "",
  });
  assert.equal(dupProto.ok, false);
  assert.match(dupProto.errors[0], /Dòng 2:.*"__proto__".*dòng 1/);

  assert.equal(
    buildTestResultPayload({
      resultType: "INVALID",
      rows: [{ id: "r1", key: "WBC", value: "7.5" }],
      conclusion: "",
    }).ok,
    false,
  );

  const parsed = parseTestResultRows({
    WBC: 7.5,
    Positive: false,
    Empty: null,
  });
  assert.deepEqual(
    parsed.map(({ key, value }) => ({ key, value })),
    [
      { key: "WBC", value: "7.5" },
      { key: "Positive", value: "false" },
      { key: "Empty", value: "" },
    ],
  );
});
