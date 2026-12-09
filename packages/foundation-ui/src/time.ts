const ISO_DATE_TIME_PATTERN = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,7})?)?(?:Z|[+-]\d{2}:?\d{2})$/;

const DATE_TIME_OPTIONS: Intl.DateTimeFormatOptions = {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
};

/** Whether a string is an unambiguous ISO 8601 date-time carrying its own offset or UTC marker. */
export function isIsoDateTimeText(value: string): boolean {
  return ISO_DATE_TIME_PATTERN.test(value);
}

/** Format a valid date/time input in the reader's language and local time zone. */
export function formatReaderDateTime(value: string | number | Date, locale: string): string {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat(locale || undefined, DATE_TIME_OPTIONS).format(date);
}

/** Format an ISO 8601 date-time string in the reader's language and local time zone; non-ISO text returns null. */
export function formatIsoDateTimeText(value: string, locale: string): string | null {
  if (!isIsoDateTimeText(value)) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : formatReaderDateTime(date, locale);
}
