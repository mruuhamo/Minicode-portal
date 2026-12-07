import { useLearning } from "../context";
import { useAsync } from "./useAsync";

/**
 * Current user from GET /api/me. A failing call (older API, network) is treated as "not an admin" so the reader
 * view keeps working; the admin pages surface the error themselves.
 */
export function useMe() {
  const { me, devRole } = useLearning();
  return useAsync(`me:${devRole?.value ?? ""}`, () => me());
}
