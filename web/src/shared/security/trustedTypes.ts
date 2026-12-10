/** Trusted Types (3.12): a `default` policy that refuses every HTML, script and script URL string. */

interface TrustedTypePolicyOptions {
  createHTML?: (input: string) => string;
  createScript?: (input: string) => string;
  createScriptURL?: (input: string) => string;
}

interface TrustedTypesApi {
  createPolicy: (name: string, options: TrustedTypePolicyOptions) => unknown;
}

const blocked = (): never => {
  throw new Error("Trusted Types: blocked");
};

export function installTrustedTypes(): void {
  const api = (window as unknown as { trustedTypes?: TrustedTypesApi }).trustedTypes;
  if (!api) return;
  try {
    api.createPolicy("default", { createHTML: blocked, createScript: blocked, createScriptURL: blocked });
  } catch {
    // A default policy exists already (hot reload): keep it.
  }
}
