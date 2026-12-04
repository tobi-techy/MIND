import { PriorValidationError } from "./errors.js";

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/** Format a cutoff as UTC. A date-only value is midnight UTC, never "now". A string is sent as given once it parses. */
export function formatCutoff(value: Date | string): string {
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) {
      throw new PriorValidationError("as_of is not a timestamp");
    }
    return value.toISOString().replace(/\.\d{3}Z$/, "Z");
  }
  if (typeof value !== "string" || value.trim() === "") {
    throw new PriorValidationError("as_of must be a Date or an ISO-8601 string");
  }
  const text = value.trim();
  if (DATE_ONLY.test(text)) {
    return `${text}T00:00:00Z`;
  }
  parseIso(text);
  return text;
}

export function parseIso(value: string): Date {
  if (!value.includes("T") && !DATE_ONLY.test(value)) {
    throw new PriorValidationError(`as_of is not a timestamp: ${value}`);
  }
  if (!/[zZ]$/.test(value) && !/[+-]\d{2}:\d{2}$/.test(value)) {
    throw new PriorValidationError("timestamp must be timezone-aware");
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    throw new PriorValidationError(`as_of is not a timestamp: ${value}`);
  }
  return date;
}

export function requireAsOf(value: Date | string | null | undefined): string {
  if (value === undefined || value === null) {
    throw new PriorValidationError("as_of is required. This client does not default it to now.");
  }
  return formatCutoff(value);
}

export function newId(prefix: string): string {
  return `${prefix}_${crypto.randomUUID().replace(/-/g, "")}`;
}
