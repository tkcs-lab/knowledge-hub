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

interface ScriptUrlPolicy {
  createScriptURL: (input: string) => string;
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

let pdfjsPolicy: ScriptUrlPolicy | null = null;
let pdfjsAllowed = "";

/**
 * The named policy `pdfjs` (listed in the CSP `trusted-types` directive): `createScriptURL` accepts only
 * the same-origin URL of the PDF.js worker asset (exact origin, path and query), nothing else.
 */
export function pdfjsScriptUrl(workerUrl: string): string {
  const allowed = new URL(workerUrl, window.location.href);
  pdfjsAllowed = allowed.href;
  const api = (window as unknown as { trustedTypes?: TrustedTypesApi }).trustedTypes;
  if (!api) return pdfjsAllowed;
  pdfjsPolicy ??= api.createPolicy("pdfjs", {
    createScriptURL: (input: string): string => {
      const url = new URL(input, window.location.href);
      if (url.origin !== window.location.origin || url.href !== pdfjsAllowed) return blocked();
      return url.href;
    },
  }) as ScriptUrlPolicy;
  return pdfjsPolicy.createScriptURL(pdfjsAllowed);
}

/** Lets libraries that read the webpack nonce (react-remove-scroll via get-nonce) tag their inline styles. */
export function installStyleNonce(): void {
  const nonce = document.querySelector('meta[name="kh-style-nonce"]')?.getAttribute("content") ?? "";
  if (nonce) (globalThis as { __webpack_nonce__?: string }).__webpack_nonce__ = nonce;
}
