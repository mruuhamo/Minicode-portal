/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_AUTH_MODE?: "dev" | "msal";
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_ENTRA_CLIENT_ID?: string;
  readonly VITE_ENTRA_TENANT_ID?: string;
  readonly VITE_API_CLIENT_ID?: string;
  readonly VITE_API_SCOPE?: string;
  readonly VITE_PLAYER?: string;
  readonly VITE_DEMO_VIDEO_URL?: string;
  readonly VITE_FEEDBACK_URL?: string;
  readonly VITE_LOGO_URL?: string;
  readonly VITE_LOGO_ALT?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
