import assert from "node:assert/strict";
import test from "node:test";

import {
  CLINIC_UTC_OFFSET,
  formatClinicDateTime,
  formatClinicDisplay,
  formatDateOnly,
  parseDateOnly,
} from "../DateTime.js";

test("formatClinicDateTime emits ISO 8601 with explicit +07:00 offset", () => {
  const pickedDate = new Date(2026, 11, 26); // 2026-12-26 local calendar date
  assert.equal(
    formatClinicDateTime(pickedDate, { hours: 9, minutes: 0 }),
    `2026-12-26T09:00:00${CLINIC_UTC_OFFSET}`,
  );
  // Near midnight: must keep exact chosen calendar date without day shift
  assert.equal(
    formatClinicDateTime(pickedDate, { hours: 0, minutes: 30 }),
    "2026-12-26T00:30:00+07:00",
  );
  assert.equal(
    formatClinicDateTime(pickedDate, { hours: 23, minutes: 59 }),
    "2026-12-26T23:59:00+07:00",
  );
});

test("parseDateOnly and formatDateOnly preserve exact YYYY-MM-DD across any device timezone", () => {
  const parsed = parseDateOnly("2026-12-26");
  assert.ok(parsed instanceof Date);
  assert.equal(parsed.getFullYear(), 2026);
  assert.equal(parsed.getMonth(), 11);
  assert.equal(parsed.getDate(), 26);
  assert.equal(formatDateOnly(parsed), "2026-12-26");

  // Reject invalid calendar dates
  assert.equal(parseDateOnly("2026-02-30"), null);
  assert.equal(parseDateOnly("not-a-date"), null);
});

test("formatClinicDisplay renders Vietnam clinic time regardless of device timezone", () => {
  // 2026-12-26T09:00:00+07:00 == 2026-12-26T02:00:00Z
  assert.deepEqual(formatClinicDisplay("2026-12-26T09:00:00+07:00"), {
    date: "26/12/2026",
    time: "09:00 AM",
  });
  assert.deepEqual(formatClinicDisplay("2026-12-26T02:00:00Z"), {
    date: "26/12/2026",
    time: "09:00 AM",
  });

  // 2026-12-26T00:30:00+07:00 == 2026-12-25T17:30:00Z
  assert.deepEqual(formatClinicDisplay("2026-12-25T17:30:00Z"), {
    date: "26/12/2026",
    time: "12:30 AM",
  });
  assert.deepEqual(formatClinicDisplay("2026-12-26T00:30:00+07:00"), {
    date: "26/12/2026",
    time: "12:30 AM",
  });
});
