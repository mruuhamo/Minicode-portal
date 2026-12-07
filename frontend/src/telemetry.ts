/**
 * Privacy-conscious usage events for the pilot. The section never sends anything itself: the host passes an
 * `onTelemetry` callback (e.g. Application Insights `trackEvent`). Events carry no user identifiers; the only free
 * text is the query of a search that returned nothing, so the content gaps can be found. Hosts that must not
 * collect even that can drop `queryText` in their callback.
 */
export type TelemetryEvent =
  | {
      name: "search";
      properties: { queryLength: number; resultCount: number; filterCount: number };
    }
  | { name: "search_no_results"; properties: { queryText: string; filterCount: number } }
  | { name: "hit_click"; properties: { minicodeId: string; rank: number; start: number } }
  | { name: "minicode_open"; properties: { minicodeId: string; start: number } }
  | { name: "feedback_click"; properties: { page: string } };

export type TelemetryHandler = (event: TelemetryEvent) => void;

/** Never let a host telemetry bug break the UI. */
export function safeTelemetry(handler: TelemetryHandler | undefined): TelemetryHandler {
  return (event) => {
    if (!handler) return;
    try {
      handler(event);
    } catch (e) {
      console.warn("Learning section telemetry handler failed", e);
    }
  };
}
