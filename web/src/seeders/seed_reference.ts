export type RequestProof = string | { historyReference: string }

// A document binding applies to a new tab. A comparison reference belongs to
// exactly one preview. Neither may turn into a registration field.
export function proofHeaders(path: string, body: unknown, proof?: RequestProof): Record<string, string> {
  if (typeof proof === 'string' && proof) return { 'X-SeedRail-Tab': proof }
  if (
    typeof proof === 'object' &&
    proof.historyReference &&
    path === 'seeders/history' &&
    body &&
    typeof body === 'object' &&
    !('confirmation' in body)
  )
    return { 'X-SeedRail-History-Reference': proof.historyReference }
  return {}
}
