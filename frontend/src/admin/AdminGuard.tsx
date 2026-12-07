import type { ReactNode } from "react";
import { ErrorMessage } from "../components/ErrorMessage";
import { useMe } from "../hooks/useMe";

/** Renders children only for users with the admin app role (the API enforces the same rule on /api/manage/*). */
export function AdminGuard({ children }: { children: ReactNode }) {
  const { data: me, error, loading } = useMe();
  if (loading)
    return (
      <p className="mcl-status" role="status">
        Checking permissions...
      </p>
    );
  if (error) return <ErrorMessage error={error} />;
  if (!me?.isAdmin)
    return (
      <div className="mcl-error" role="alert">
        The admin view needs the {me?.adminRole ?? "Learning.Admin"} role. Ask the Learning section owners for access.
      </div>
    );
  return <>{children}</>;
}
