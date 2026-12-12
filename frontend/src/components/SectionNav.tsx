import { NavLink, useLocation } from "react-router";
import { useLearning, useLinks, type DevRole } from "../context";
import { useMe } from "../hooks/useMe";

/** Section navigation: Minicodes, Admin (Learning.Admin only), pilot feedback link and the local dev role switch. */
export function SectionNav() {
  const { feedbackUrl, devRole, telemetry, root } = useLearning();
  const links = useLinks();
  const { data: me } = useMe();
  const location = useLocation();

  if (!me?.isAdmin && !feedbackUrl && !devRole) return null;
  const sub = location.pathname.slice(root.length);
  const page = sub.startsWith("/admin") ? "admin" : sub.startsWith("/upload") ? "upload" : location.pathname.includes("/minicodes/") ? "detail" : "listing";

  return (
    <nav className="mcl-nav" aria-label="Learning section">
      <ul className="mcl-nav__links">
        <li>
          <NavLink to={links.listing()} end>
            Minicodes
          </NavLink>
        </li>
        {me?.isAdmin && (
          <li>
            <NavLink to={links.admin()}>Admin</NavLink>
          </li>
        )}
      </ul>
      <div className="mcl-nav__tools">
        {me?.isAdmin && (
          <NavLink className="mcl-button mcl-button--primary mcl-nav__upload" to={links.upload()}>
            Upload
          </NavLink>
        )}
        {devRole && (
          <label className="mcl-devrole">
            <span>Dev role</span>
            <select
              aria-label="Development role"
              value={devRole.value}
              onChange={(e) => devRole.set(e.target.value as DevRole)}
            >
              <option value="admin">Admin (Learning.Admin)</option>
              <option value="reader">Reader (no roles)</option>
            </select>
          </label>
        )}
        {feedbackUrl && (
          <a
            className="mcl-button mcl-feedback"
            href={feedbackUrl}
            target="_blank"
            rel="noreferrer"
            onClick={() => telemetry({ name: "feedback_click", properties: { page } })}
          >
            Give feedback<span className="mcl-visually-hidden"> (opens in a new tab)</span>
          </a>
        )}
      </div>
    </nav>
  );
}
