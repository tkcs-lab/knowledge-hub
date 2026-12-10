/**
 * Trusted Types (3.12): a `default` policy. Owner decision: `createHTML` accepts a string only when it
 * contains no `<` (Mantine writes its theme CSS variables as text of a `<style>` element; CSS or plain text
 * cannot create markup). Any string with `<` and every script and script URL string is refused.
 */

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

const textOnly = (input: string): string => {
  if (input.includes("<")) return blocked();
  return input;
};

export function installTrustedTypes(): void {
  const api = (window as unknown as { trustedTypes?: TrustedTypesApi }).trustedTypes;
  if (!api) return;
  try {
    api.createPolicy("default", { createHTML: textOnly, createScript: blocked, createScriptURL: blocked });
  } catch {
    // A default policy exists already (hot reload): keep it.
  }
}
