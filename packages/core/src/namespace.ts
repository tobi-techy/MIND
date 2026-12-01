/**
 * Namespace helpers — isolation boundaries for retrieval and storage.
 * Typical forms: strategy:…, agent:…, user:…
 */

const NAMESPACE_RE = /^[a-z][a-z0-9_-]*:[a-zA-Z0-9_.:-]+$/;

export function isValidNamespace(value: string): boolean {
  return NAMESPACE_RE.test(value);
}

export function assertNamespace(value: string): string {
  if (!isValidNamespace(value)) {
    throw new Error(
      `Invalid namespace "${value}". Expected form like "agent:long-tail-researcher" or "strategy:mean-reversion-v1".`,
    );
  }
  return value;
}

export function namespaceKind(value: string): string {
  const kind = value.split(":")[0];
  if (!kind) {
    throw new Error(`Invalid namespace "${value}"`);
  }
  return kind;
}
