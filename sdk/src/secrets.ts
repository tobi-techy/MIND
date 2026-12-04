import { PriorValidationError } from "./errors.js";

const SECRET_KEYS = new Set([
  "private_key",
  "secret_key",
  "seed",
  "seed_phrase",
  "mnemonic",
  "keypair",
  "secret",
]);

export function rejectSecrets(value: unknown, path = "facts"): void {
  if (Array.isArray(value)) {
    if (
      value.length === 64 &&
      value.every((item) => typeof item === "number" && Number.isInteger(item) && item >= 0 && item <= 255)
    ) {
      throw new PriorValidationError(`refusing to record keypair-shaped list at ${path}`);
    }
    value.forEach((item, index) => rejectSecrets(item, `${path}[${index}]`));
    return;
  }
  if (!value || typeof value !== "object") return;
  for (const [key, item] of Object.entries(value)) {
    if (SECRET_KEYS.has(key.toLowerCase())) {
      throw new PriorValidationError(`refusing to record secret field ${path}.${key}`);
    }
    rejectSecrets(item, `${path}.${key}`);
  }
}
