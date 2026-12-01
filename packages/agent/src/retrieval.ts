/**
 * Phase 0 retrieval stub — returns empty memory.
 * Phase 1+ will hybrid-search Skills/Facts by namespace + regime tags.
 */

export interface RetrievedMemory {
  skills: Record<string, unknown>[];
  facts: Record<string, unknown>[];
  note: string;
}

export interface RetrievalQuery {
  namespace: string;
  regimeTags: string[];
  queryText?: string;
}

export async function retrieveMemory(_query: RetrievalQuery): Promise<RetrievedMemory> {
  return {
    skills: [],
    facts: [],
    note: "Phase 0: retrieval stub — no memory injected.",
  };
}
