export const CLINIC_UTC_OFFSET = "+07:00";
export const CLINIC_UTC_OFFSET_MINUTES = 7 * 60;

const pad2 = (value) => String(value).padStart(2, "0");

/**
 * Format a calendar Date object as date-only YYYY-MM-DD from local calendar
 * fields (never via toISOString(), which converts to UTC and can shift days).
 */
export const formatDateOnly = (date) => {
  const year = date.getFullYear();
  const month = pad2(date.getMonth() + 1);
  const day = pad2(date.getDate());
  return `${year}-${month}-${day}`;
};

/**
 * Parse a date-only YYYY-MM-DD string into a local calendar Date without
 * invoking JavaScript's UTC-midnight parsing (`new Date("YYYY-MM-DD")`),
 * which shifts backward by one day on negative-offset devices.
 */
export const parseDateOnly = (dateStr) => {
  if (!dateStr || typeof dateStr !== "string") return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr.trim());
  if (!match) return null;

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const parsed = new Date(year, month - 1, day);

  if (
    parsed.getFullYear() !== year ||
    parsed.getMonth() !== month - 1 ||
    parsed.getDate() !== day
  ) {
    return null;
  }
  return parsed;
};

/**
 * Build an ISO 8601 datetime string with explicit Vietnam clinic offset (+07:00)
 * directly from user-selected calendar date and clock time.
 * Independent of the device's OS timezone and free from double conversion.
 */
export const formatClinicDateTime = (date, time) => {
  const datePart = formatDateOnly(date);
  const hours = pad2(time.hours);
  const minutes = pad2(time.minutes);
  const seconds = pad2(time.seconds ?? 0);
  return `${datePart}T${hours}:${minutes}:${seconds}${CLINIC_UTC_OFFSET}`;
};

/**
 * Format an ISO 8601 instant (with Z or explicit offset) for display in
 * Vietnam clinic time (+07:00), independent of device timezone.
 */
export const formatClinicDisplay = (isoString) => {
  if (!isoString) return { date: "--/--/----", time: "--:--" };
  const ms = Date.parse(isoString);
  if (Number.isNaN(ms)) return { date: "--/--/----", time: "--:--" };

  const shifted = new Date(ms + CLINIC_UTC_OFFSET_MINUTES * 60 * 1000);
  const day = pad2(shifted.getUTCDate());
  const month = pad2(shifted.getUTCMonth() + 1);
  const year = shifted.getUTCFullYear();
  const hour24 = shifted.getUTCHours();
  const minutes = pad2(shifted.getUTCMinutes());
  const period = hour24 >= 12 ? "PM" : "AM";
  const hour12 = pad2(hour24 % 12 === 0 ? 12 : hour24 % 12);

  return {
    date: `${day}/${month}/${year}`,
    time: `${hour12}:${minutes} ${period}`,
  };
};
