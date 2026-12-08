import type { Expiry } from "../api/types";
import { formatDate } from "../format";

/** "Expires in N days" / "Expired" badge; renders nothing unless the API flags the recording (EXPIRY_WARNING_DAYS). */
export function ExpiryBadge({ item }: { item: Expiry }) {
  if (!item.expiryStatus) return null;
  const date = formatDate(item.expiresAt?.slice(0, 10) ?? null);
  if (item.expiryStatus === "expired") {
    return (
      <span className="mcl-badge mcl-badge--danger" title={date ? `Recording expired on ${date}` : undefined}>
        Expired
      </span>
    );
  }
  const days = item.expiresInDays ?? 0;
  const text = days <= 0 ? "Expires today" : `Expires in ${days} ${days === 1 ? "day" : "days"}`;
  return (
    <span className="mcl-badge mcl-badge--warn" title={date ? `The recording will be removed on ${date}` : undefined}>
      {text}
    </span>
  );
}
