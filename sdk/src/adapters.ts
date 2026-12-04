import { ApiError, PriorValidationError, RouteUnavailable, TransportError } from "./errors.js";
import type { ExecutionJson } from "./types.js";
import type { Prior } from "./client.js";

const EXECUTION_ROUTE = "/cases/{id}/execution";

export interface SwapInput {
  case?: { id?: string };
  caseId?: string;
  inputMint?: string;
  outputMint?: string;
  amount?: number | string;
  [key: string]: unknown;
}

export interface Recording {
  recorded: boolean;
  route: string;
  execution: ExecutionJson | null;
  error: RouteUnavailable | ApiError | PriorValidationError | TransportError | null;
}

export type Wrapped<T> = ((input: SwapInput) => Promise<T>) & {
  lastRecording: Recording | null;
};

/**
 * Wraps the caller's swap function. It does not sign, and it does not invent a fill.
 * Attaching the execution needs POST /cases/{id}/execution, which this API does not serve.
 */
export class JupiterAdapter {
  constructor(private readonly client: Prior) {}

  wrap<T>(fn: (input: SwapInput) => T | Promise<T>): Wrapped<T> {
    const wrapped = (async (input: SwapInput) => {
      let result: T;
      try {
        result = await fn(input);
      } catch (error) {
        wrapped.lastRecording = await this.note(input, null, error);
        throw error;
      }
      const execution = extractExecution(result);
      wrapped.lastRecording = await this.note(input, execution, null);
      if (this.client.strict && wrapped.lastRecording.error) {
        throw wrapped.lastRecording.error;
      }
      return result;
    }) as Wrapped<T>;
    wrapped.lastRecording = null;
    return wrapped;
  }

  private async note(
    input: SwapInput,
    execution: ExecutionJson | null,
    swapError: unknown,
  ): Promise<Recording> {
    const caseId = input.caseId ?? input.case?.id;
    if (!caseId) {
      return {
        recorded: false,
        route: EXECUTION_ROUTE,
        execution,
        error: new PriorValidationError("case id is required to attach an execution"),
      };
    }
    const route = `/cases/${encodeURIComponent(caseId)}/execution`;
    try {
      await this.client.post(route, {
        execution,
        failed: swapError !== null,
      });
      return { recorded: true, route, execution, error: null };
    } catch (error) {
      if (error instanceof ApiError && error.status === 404 && error.message.includes("unknown route")) {
        return {
          recorded: false,
          route: EXECUTION_ROUTE,
          execution,
          error: new RouteUnavailable("POST", EXECUTION_ROUTE),
        };
      }
      if (error instanceof ApiError || error instanceof PriorValidationError || error instanceof TransportError) {
        return { recorded: false, route, execution, error };
      }
      return {
        recorded: false,
        route,
        execution,
        error: new TransportError("upstream_unavailable"),
      };
    }
  }
}

function extractExecution(result: unknown): ExecutionJson | null {
  if (!result || typeof result !== "object") return null;
  const source = result as Record<string, unknown>;
  const picked: ExecutionJson = {};
  copyNumber(picked, "quote_price", source.quote_price ?? source.quotePrice);
  copyNumber(picked, "fill_price", source.fill_price ?? source.fillPrice);
  copyNumber(picked, "slippage_pct", source.slippage_pct ?? source.slippagePct);
  copyNumber(picked, "fees_usd", source.fees_usd ?? source.feesUsd);
  copyNumber(picked, "filled_pct", source.filled_pct ?? source.filledPct);
  const sig = source.tx_sig ?? source.txSig;
  if (typeof sig === "string") picked.tx_sig = sig;
  const status = source.status;
  if (typeof status === "string") picked.status = status;
  return Object.keys(picked).length === 0 ? null : picked;
}

function copyNumber(target: ExecutionJson, key: keyof ExecutionJson, value: unknown): void {
  if (typeof value === "number" && Number.isFinite(value)) {
    (target as Record<string, number>)[key] = value;
  }
}
