import type { IPublicClientApplication } from "@azure/msal-browser";
import { MsalProvider } from "@azure/msal-react";
import { useMemo, useState, type ReactNode } from "react";
import { BrowserRouter, Route, Routes, useInRouterContext } from "react-router";
import { AdminEditPage } from "./admin/AdminEditPage";
import { AdminGuard } from "./admin/AdminGuard";
import { AdminListPage } from "./admin/AdminListPage";
import { createApiClient, type TokenProvider } from "./api/client";
import type { Me, Taxonomy } from "./api/types";
import { AuthGate } from "./auth/AuthGate";
import { createMsalTokenProvider } from "./auth/msal";
import { SectionNav } from "./components/SectionNav";
import { LearningContext, type DevRole, type LearningContextValue } from "./context";
import { DetailPage } from "./pages/DetailPage";
import { ListingPage } from "./pages/ListingPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { demoVideoFor } from "./player/demoVideo";
import type { PlayerMode, PlayerOptions } from "./player/types";
import { safeTelemetry, type TelemetryHandler } from "./telemetry";
import { UploadPage } from "./upload/UploadPage";
import "./styles.css";

export interface LearningSectionProps {
  /** Search API base URL including `/api`. Default `/api` (same origin or dev proxy). */
  apiBaseUrl?: string;
  /** URL path the section is mounted at, e.g. `/learning`. Default `/`. */
  basePath?: string;
  /**
   * The portal's MSAL instance (already `initialize()`d). When given, the section requires sign-in and
   * acquires API tokens for `apiScopes` with it. Omit it (and `getAccessToken`) for dev mode with AUTH_MODE=dev.
   */
  msalInstance?: IPublicClientApplication;
  /** Delegated scopes for the Search API, e.g. `["api://<api-client-id>/Learning.Read"]`. */
  apiScopes?: string[];
  /** Alternative to `msalInstance`: the portal supplies tokens itself. Takes precedence over `msalInstance`. */
  getAccessToken?: TokenProvider;
  /** Video player selection, or full player options (custom component, HTML5 source). Default `auto`. */
  player?: PlayerMode | PlayerOptions;
  /**
   * HTML5 video used when the Stream embed isn't available (local demo with mock data).
   * An `{id}` placeholder is replaced with the minicode id, e.g. `/local-media/{id}.mp4`.
   */
  demoVideoUrl?: string;
  /** Pilot feedback form (e.g. Microsoft Forms). Shows a "Give feedback" button when set. */
  feedbackUrl?: string;
  /** Usage events without user identifiers (see `TelemetryEvent`); wire to Application Insights `trackEvent`. */
  onTelemetry?: TelemetryHandler;
  /**
   * Local development only (API with AUTH_MODE=dev): show a role switch that sends `X-Dev-Roles` so the reader and
   * admin views can be tried without Entra. Never enable it in the portal.
   */
  devRoleToggle?: boolean;
  className?: string;
}

const DEV_ROLE_KEY = "mcl-dev-role";

const normalizeBase = (basePath: string) => {
  const trimmed = basePath.replace(/\/+$/, "");
  return trimmed === "" ? "" : trimmed.startsWith("/") ? trimmed : `/${trimmed}`;
};

function cached<T>(load: () => Promise<T>): () => Promise<T> {
  let promise: Promise<T> | undefined;
  return () => {
    promise ??= load().catch((e: unknown) => {
      promise = undefined; // retry on next use
      throw e;
    });
    return promise;
  };
}

function initialDevRole(): DevRole {
  try {
    return sessionStorage.getItem(DEV_ROLE_KEY) === "reader" ? "reader" : "admin";
  } catch {
    return "admin";
  }
}

/**
 * The Learning section: minicode listing with search and filters, a detail page with video and jump-to-timestamp,
 * and the admin view (`admin`, Learning.Admin role only) for correcting titles and tags, and `upload` (also
 * Learning.Admin) for adding a minicode that wasn't ingested from the Teams channel.
 *
 * Mount it either inside the portal's own React Router (a route like `/learning/*`; pass the same `basePath`), or
 * standalone, in which case it creates its own `BrowserRouter` with `basename={basePath}`.
 */
export function LearningSection({
  apiBaseUrl = "/api",
  basePath = "/",
  msalInstance,
  apiScopes = [],
  getAccessToken,
  player = "auto",
  demoVideoUrl,
  feedbackUrl,
  onTelemetry,
  devRoleToggle = false,
  className,
}: LearningSectionProps) {
  const inRouter = useInRouterContext();
  const scopesKey = apiScopes.join(" ");
  const [devRole, setDevRole] = useState<DevRole>(initialDevRole);

  const base = useMemo<Omit<LearningContextValue, "telemetry">>(() => {
    const scopes = scopesKey ? scopesKey.split(" ") : [];
    const getToken = getAccessToken ?? (msalInstance ? createMsalTokenProvider(msalInstance, scopes) : undefined);
    const api = createApiClient({
      baseUrl: apiBaseUrl,
      getToken,
      devRoles: devRoleToggle ? () => (devRole === "reader" ? "none" : undefined) : undefined,
    });
    const options: PlayerOptions = typeof player === "string" ? { mode: player } : player;
    const playerOptions: PlayerOptions = demoVideoUrl && !options.videoUrl ? { ...options, videoUrl: (m) => demoVideoFor(demoVideoUrl, m.id) } : options;
    return {
      api,
      root: inRouter ? normalizeBase(basePath) : "",
      player: playerOptions,
      taxonomy: cached<Taxonomy>(() => api.getTaxonomy()),
      me: cached<Me>(() => api.me()),
      feedbackUrl,
      devRole: devRoleToggle
        ? {
            value: devRole,
            set: (role) => {
              try {
                sessionStorage.setItem(DEV_ROLE_KEY, role);
              } catch {
                // storage unavailable; the switch still works for this page view
              }
              setDevRole(role);
            },
          }
        : undefined,
    };
  }, [apiBaseUrl, basePath, getAccessToken, msalInstance, scopesKey, player, demoVideoUrl, inRouter, feedbackUrl, devRoleToggle, devRole]);
  // separate memo: an inline onTelemetry from the host must not recreate the API client and caches
  const value = useMemo<LearningContextValue>(() => ({ ...base, telemetry: safeTelemetry(onTelemetry) }), [base, onTelemetry]);

  let content: ReactNode = (
    <LearningContext.Provider value={value}>
      <SectionNav />
      <Routes>
        <Route index element={<ListingPage />} />
        <Route path="minicodes/:id" element={<DetailPage />} />
        <Route
          path="admin"
          element={
            <AdminGuard>
              <AdminListPage />
            </AdminGuard>
          }
        />
        <Route
          path="admin/minicodes/:id"
          element={
            <AdminGuard>
              <AdminEditPage />
            </AdminGuard>
          }
        />
        <Route
          path="upload"
          element={
            <AdminGuard>
              <UploadPage />
            </AdminGuard>
          }
        />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </LearningContext.Provider>
  );
  if (!inRouter) content = <BrowserRouter basename={normalizeBase(basePath) || "/"}>{content}</BrowserRouter>;
  if (msalInstance && !getAccessToken) {
    content = (
      <MsalProvider instance={msalInstance}>
        <AuthGate scopes={apiScopes}>{content}</AuthGate>
      </MsalProvider>
    );
  }

  return <div className={`mcl-root${className ? ` ${className}` : ""}`}>{content}</div>;
}
