/**
 * Centralized Application Mode Configuration.
 *
 * Defaults to normal application mode (Building Mode disabled).
 * Set VITE_BUILDING_MODE=true to enable the Building Mode landing page.
 */
export function isBuildingMode() {
  const raw = import.meta.env.VITE_BUILDING_MODE;
  if (raw === undefined || raw === null || String(raw).trim() === '') {
    return false;
  }
  const normalized = String(raw).trim().toLowerCase();
  return normalized === 'true' || normalized === '1' || normalized === 'yes';
}
