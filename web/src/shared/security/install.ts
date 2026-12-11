// Imported first by both main.tsx files, so the policy exists before any other module runs.
import { installStyleNonce, installTrustedTypes } from "./trustedTypes";

installTrustedTypes();
installStyleNonce();
