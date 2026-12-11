/**
 * Centralized Application Mode Configuration.
 *
 * Defaults to Building Mode enabled so no login, registration, or dashboard
 * routes are accessible until VITE_BUILDING_MODE is explicitly set to "false".
 */
export function isBuildingMode() {
  const raw = import.meta.env.VITE_BUILDING_MODE;
  if (raw === undefined || raw === null || String(raw).trim() === '') {
    return true;
  }
  return String(raw).trim().toLowerCase() !== 'false';
}
